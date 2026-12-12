"""引流文件清理测试。

两块内容：
1. 关键词规则（yinliu_filter）—— 重点锁定 2026-10-14 追加的高频漏网词
2. 文本替换模式的清理接入（text_replacer）—— 确保转存后会调用清理，
   且失败时不阻断主流程
"""
import inspect
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.yinliu_filter import match_yinliu, DEFAULT_KEYWORDS
from core import text_replacer as tr


class TestKeywordRules(unittest.TestCase):
    """实测漏网的真实文件名，必须判为引流。"""

    YINLIU_SAMPLES = [
        ("学习资料QQ群4.jpg", "QQ群"),
        ("夸克资料分享群E.png", "分享群"),
        ("资料导航库在线表格（每日更新）.jpg", "资料导航"),
        ("更多资源.txt", "更多资源"),
        ("进群领取.png", "进群"),
        ("客服微信.jpg", "客服"),
    ]

    MUST_KEEP = [
        "99999.pdf",
        "数学1年级上册SJ版.pdf",
        "数学6年级上册SJ版.pdf",
        "2027《王朝霞•培优100分》（1-6年级上）（数学）（苏教版）",
        "Just Dance 2021.nsp",
    ]

    def test_yinliu_detected(self):
        for name, _ in self.YINLIU_SAMPLES:
            ok, why = match_yinliu(name, 100 * 1024)
            self.assertTrue(ok, f"{name!r} 应判为引流（未命中）")

    def test_normal_files_kept(self):
        """不能误伤正常资料。"""
        for name in self.MUST_KEEP:
            ok, why = match_yinliu(name, 100 * 1024)
            self.assertFalse(ok, f"{name!r} 被误判为引流: {why}")

    def test_added_keywords_present(self):
        for kw in ("分享群", "资料群", "导航库", "资料导航", "在线表格",
                   "资料库", "资源库", "进群", "客服"):
            self.assertIn(kw, DEFAULT_KEYWORDS, f"缺少关键词 {kw!r}")

    def test_small_math_pdf_not_flagged(self):
        """小体积 PDF 在保守模式下不应仅因后缀被删。"""
        ok, _ = match_yinliu("数学3年级上册SJ版.pdf", 200 * 1024)
        self.assertFalse(ok)


class TestHomophoneAds(unittest.TestCase):
    """2026-12-08 实测：一整轮 70 个文件删 0 个，因为广告全写成了谐音。

    真实目录（迅雷分享里原样出现）：
        防失联进QQ裙+浮力        ← 「裙」=群、「浮力」=福利
        防失联进乐开花 V群
        裙满加：xcp1217love 拉进裙
        防失联V裙.jpg
        🔥防失联请加备用群
    """

    ADS = [
        "防失联进QQ裙+浮力",
        "防失联进乐开花 V群",
        "裙满加：xcp1217love 拉进裙",
        "防失联V裙.jpg",
        "🔥防失联请加备用群",
    ]

    def test_variant_ads_detected(self):
        for name in self.ADS:
            ok, why = match_yinliu(name, 0)
            self.assertTrue(ok, f"{name!r} 应判为引流（未命中）")

    def test_normal_audio_kept(self):
        """同一个目录里的正片音频不能跟着被删。"""
        ok, why = match_yinliu("ost 音频", 0)
        self.assertFalse(ok, f"ost 音频 被误判: {why}")

    def test_own_flumei_collection_kept(self):
        """「浮力大合集」是自家内容目录，不能因 浮力→福利 被端掉。"""
        for name in ("浮力大合集🥩", "G-孤渔归晏1-3季+浮力🥩(6)",
                     "更多浮力，汛蕾嗖（点点爱动漫）"):
            ok, why = match_yinliu(name, 0)
            self.assertFalse(ok, f"{name!r} 被误判为引流: {why}")

    def test_dress_title_kept(self):
        """「裙」只在组合词里才算，单字不能当关键词。"""
        ok, _ = match_yinliu("连衣裙的夏天01", 0)
        self.assertFalse(ok)


class TestWeakKeywords(unittest.TestCase):
    """谐音/话术词：只在「小文件 + 图片/文本」上生效。

    实测同一资源目录下的漏网项：
        追剧浮力.jpg / 追剧浮力(1).jpg   （「浮力」=「福利」）
        不会解压的看这里！！.txt
    """

    def test_homophone_image_deleted(self):
        for name in ("追剧浮力.jpg", "追剧浮力(1).jpg"):
            ok, reason = match_yinliu(name, 200 * 1024)
            self.assertTrue(ok, f"{name} 应判为引流")
            self.assertIn("浮力", reason)

    def test_guide_txt_deleted(self):
        ok, reason = match_yinliu("不会解压的看这里！！.txt", 3 * 1024)
        self.assertTrue(ok)
        self.assertIn("不会解压", reason)

    def test_big_pdf_with_same_word_kept(self):
        """《浮力原理》是 20MB 正课 PDF，不能因为谐音被删。"""
        ok, _ = match_yinliu("浮力原理与应用.pdf", 20 * 1024 * 1024)
        self.assertFalse(ok)

    def test_video_with_same_word_kept(self):
        """浮力.mp4 是视频，不在图片/文本白名单里，不删。"""
        ok, _ = match_yinliu("浮力.mp4", 800 * 1024)
        self.assertFalse(ok)

    def test_welfare_episode_video_kept(self):
        """正剧特辑「中秋福利.mp4」不能因「福利」二字被删（2026-12-09 事故）。

        「福利」是强关键词，曾把《古早主仆虐文》里的正片特辑误删。
        修复：视频后缀对「福利/浮力」豁免，其余引流话术照常生效。
        """
        for name in ("中秋福利.mp4", "情人节福利番外.mkv", "福利特辑.MP4"):
            ok, _ = match_yinliu(name, 800 * 1024 * 1024)
            self.assertFalse(ok, f"{name} 是正片，不应判为引流")
        # 视频文件若同时命中真引流话术，仍要删
        ok, reason = match_yinliu("中秋福利进QQ群领.mkv", 2 * 1024 * 1024)
        self.assertTrue(ok)
        self.assertNotIn("福利", reason)

    def test_normal_image_kept(self):
        ok, _ = match_yinliu("封面.jpg", 300 * 1024)
        self.assertFalse(ok)


class TestCleanupIntegration(unittest.TestCase):
    """文本替换模式的清理接入。"""

    def setUp(self):
        self.src = inspect.getsource(tr._save_and_share_quark)

    def test_cleanup_is_called(self):
        self.assertIn("clean_yinliu_after_save", self.src)

    def test_paths_resolved_before_cleanup(self):
        self.assertIn("_resolve_top_fids_to_paths", self.src)

    def test_own_folder_excluded(self):
        """必须排除自己的引流文件夹，否则重跑时会把上次复制的删掉。"""
        self.assertIn("cleanup_excludes", self.src)
        self.assertIn("own_folder", self.src)

    def test_respects_enabled_flag(self):
        self.assertIn('filter_cfg.get("enabled")', self.src)

    def test_cleanup_failure_does_not_raise(self):
        """清理异常必须被吞掉，不能阻断转存/分享。"""
        self.assertIn("引流清理异常", self.src)

    def test_order_cleanup_before_share(self):
        """清理要在 share_run 之前——否则分享出去的还是带引流的目录。"""
        i_clean = self.src.find("clean_yinliu_after_save")
        i_share = self.src.find("manager.share_run")
        self.assertGreater(i_clean, 0)
        self.assertGreater(i_share, 0)
        self.assertLess(i_clean, i_share, "清理应早于分享")

    def test_no_local_file_upload(self):
        """本地引流文件已整体移除：这条链路里不该再出现任何上传调用。"""
        self.assertNotIn("_upload_yinliu_files", self.src)
        self.assertNotIn("pdf_path", self.src)
        self.assertNotIn("fallback_upload", self.src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
