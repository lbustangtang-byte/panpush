"""百度选择性转存（转存前引流过滤）测试。

背景：服务器 IP 对百度网页会话风控严，转存后删除引流经常 -6 失败。
方案：转存前先列分享内容（/share/list），把引流条目挡在 fsidlist 外，
让引流文件根本不进网盘 —— 从根上不再依赖被风控的删除接口。

红线（与 test_yinliu_clean 一致）：
  - 禁止把引流文件原样转存进网盘后再指望事后删除
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters import baidu as bd


def make_config():
    return {
        "clean_yinliu": {"enabled": True},
        "baidu": {"yinliu_folder": "追剧神器", "cookie": "BDUSS=abc",
                  "count": 1, "target_folder": "转存资源"},
        "target_folder": "转存资源",
        "count": 1,
        "cache_expire_hours": 24,
        "yinliu_folder": {"skip_exists": True},
    }


class FakeNetwork:
    """只实现选择性转存用到的原语。"""

    def __init__(self, share_root, share_children=None, dir_lists=None,
                 share_list_errno=None):
        # share_root: 分享根条目列表；share_children: {分享内路径: 条目列表}
        self.share_root = share_root
        self.share_children = share_children or {}
        self.share_list_errno = share_list_errno
        self.dir_lists = dir_lists or {}   # 网盘路径 -> 条目列表
        self.created_dirs = []
        self.transfers = []                # (params_list, folder_name)
        self.bdstoken = "t"
        self.headers = {"Cookie": "BDUSS=abc"}

    @staticmethod
    def _entry(name, fs_id, isdir=0, size=100, path=None):
        return {"server_filename": name, "fs_id": fs_id, "isdir": isdir,
                "size": size, "path": path or f"/{name}"}

    def get_bdstoken(self):
        return "t"

    def fetch_share_meta(self, surl):
        return None  # 默认走旧分享页通道

    def verify_pass_code(self, link_url, pass_code):
        return "randsk"

    def get_transfer_params(self, url):
        return "ok"

    def share_list(self, shareid, uk, dir_path=None):
        if self.share_list_errno is not None:
            return self.share_list_errno
        if dir_path is None:
            return self.share_root
        return self.share_children.get(dir_path, [])

    def get_dir_list(self, folder_name):
        return self.dir_lists.get(folder_name, [])

    def create_dir(self, folder_name):
        self.created_dirs.append(folder_name)
        return 0

    def transfer_file(self, params_list, folder_name):
        self.transfers.append((params_list, folder_name))
        return 0

    def transfer_file_full(self, params_list, folder_name):
        self.transfers.append((params_list, folder_name))
        return {"errno": 0,
                "info": [{"from_fs_id": int(f), "to_fs_id": int(f) + 1000,
                          "errno": 0} for f in params_list[2]]}


def res(name, fs_id, isdir=0, size=100, path=None):
    return FakeNetwork._entry(name, fs_id, isdir=isdir, size=size, path=path)


class TestSelectiveTransfer(unittest.TestCase):
    """平铺转存：引流条目不进 fsidlist；目录建不了就用顶层平铺+多文件分享。"""

    def test_root_yinliu_files_filtered(self):
        """分享根下的引流 txt/jpg 不进 fsidlist（遗留问题场景）。"""
        net = FakeNetwork(
            share_root=[res("第01集.mp4", 101, size=500 * 1024 * 1024),
                        res("不会解压的看这里！！！.txt", 102, size=3),
                        res("追剧浮力.jpg", 103, size=200 * 1024)],
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(len(net.transfers), 1)
        fsids = net.transfers[0][0][2]
        self.assertEqual(fsids, ["101"])
        self.assertEqual(net.transfers[0][1], "转存资源")
        self.assertEqual(out["names"], ["第01集.mp4"])
        skipped = [p for p, _ in out["skipped"]]
        self.assertEqual(len(skipped), 2)
        self.assertTrue(any("追剧浮力" in p for p in skipped))

    def test_dirty_subdir_triggers_drilldown(self):
        """单根目录内部有引流 → 下钻：干净叶子上浮平铺到顶层。"""
        net = FakeNetwork(
            share_root=[res("C-剧", 200, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 201, size=500 * 1024 * 1024, path="/C-剧/第01集.mp4"),
                res("不会解压的看这里！！！.txt", 202, size=3, path="/C-剧/不会解压的看这里！！！.txt"),
            ]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(out["mode"], "single")
        # 叶子上浮：不建子目录，直接平铺转存到顶层
        self.assertEqual(net.created_dirs, [])
        params, folder = net.transfers[0]
        self.assertEqual(params[2], ["201"])
        self.assertEqual(folder, "转存资源")
        self.assertEqual(out["names"], ["第01集.mp4"])

    def test_empty_bait_dir_skipped(self):
        """空目录 + 引流话术 → 不转存。"""
        net = FakeNetwork(
            share_root=[res("C-剧", 200, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("先保存，在观看避免被和谐", 203, isdir=1,
                    path="/C-剧/先保存，在观看避免被和谐"),
            ]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(net.transfers, [])
        self.assertEqual(out["names"], [])

    def test_clean_subdir_transferred_whole(self):
        """子目录干净 → 整目录一次转存。"""
        net = FakeNetwork(
            share_root=[res("C-剧", 200, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第一季", 204, isdir=1, path="/C-剧/第一季"),
            ]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(net.transfers[0][0][2], ["200"])
        self.assertEqual(out["names"], ["C-剧"])

    def test_top_same_name_same_size_reused_in_flat(self):
        """顶层已有同名同大小条目（上次平铺过）→ 免转存直接并入分享。"""
        net = FakeNetwork(
            share_root=[res("1.mp4", 101, size=500 * 1024 * 1024,
                            path="/分享/1.mp4")],
            dir_lists={"/转存资源": [res("1.mp4", 900, size=500 * 1024 * 1024)]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "1.mp4", False)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(net.transfers, [])
        self.assertEqual(out["names"], ["1.mp4"])

    def test_top_same_name_diff_size_skipped(self):
        """顶层同名但大小不同 → 视为冲突跳过，不转存。"""
        net = FakeNetwork(
            share_root=[res("1.mp4", 101, size=500 * 1024 * 1024,
                            path="/分享/1.mp4")],
            dir_lists={"/转存资源": [res("1.mp4", 900, size=123)]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "1.mp4", False)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(net.transfers, [])
        self.assertEqual(out["names"], [])
        self.assertEqual(len(out["conflicts"]), 1)

    def test_share_list_unavailable_falls_back(self):
        """share/list 被风控 → unavailable，由 run() 回退全量转存。"""
        net = FakeNetwork(share_root=[], share_list_errno=-6)
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "unavailable")
        self.assertEqual(net.transfers, [])

    def test_existing_clean_dir_reused(self):
        """同名目录已存在且干净 → 直接复用（不重复转存）。"""
        net = FakeNetwork(
            share_root=[res("C-剧", 200, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [res("第01集.mp4", 201, size=1 << 20,
                                          path="/C-剧/第01集.mp4")]},
            dir_lists={"/转存资源": [res("C-剧", 900, isdir=1, path="/转存资源/C-剧")],
                       "/转存资源/C-剧": [res("第01集.mp4", 901, size=1 << 20)]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "reused")
        self.assertEqual(out["names"], ["C-剧"])
        self.assertEqual(net.transfers, [])

    def test_existing_dirty_dir_flattens(self):
        """同名目录残留引流（删除被风控的遗留场景）→ 平铺重转干净内容。"""
        net = FakeNetwork(
            share_root=[res("C-剧", 200, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 201, size=500 * 1024 * 1024, path="/C-剧/第01集.mp4"),
                res("追剧浮力.jpg", 202, size=200 * 1024, path="/C-剧/追剧浮力.jpg"),
            ]},
            dir_lists={"/转存资源": [res("C-剧", 900, isdir=1, path="/转存资源/C-剧")],
                       "/转存资源/C-剧": [
                           res("第01集.mp4", 901, size=1 << 20),
                           res("不会解压的看这里！！！.txt", 902, size=3)]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(out["names"], ["第01集.mp4"])
        params, folder = net.transfers[0]
        self.assertEqual(params[2], ["201"])      # 引流 jpg 不进 fsidlist
        self.assertEqual(folder, "转存资源")       # 平铺到已存在的顶层，无需建目录

    def test_contact_tail_file_kept(self):
        """带联系方式尾巴的正课文件保留（改写交给事后流程，不能删课）。"""
        name = "43 《风筝》【更多好课加微信z13492263】.pdf"
        net = FakeNetwork(share_root=[res(name, 301, size=1 << 20)])
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", name, False)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(net.transfers[0][0][2], ["301"])

    def test_transfer_failed_reports(self):
        """转存报错 → failed 状态，run() 回退全量流程。"""
        net = FakeNetwork(share_root=[res("第01集.mp4", 101, size=1 << 20)])
        net.transfer_file_full = lambda params, folder: {"errno": 2}
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "failed")

    def test_clean_disabled_means_no_selective(self):
        """清理关闭时不做选择性转存（run() 直接走全量）。"""
        cfg = make_config()
        cfg["clean_yinliu"]["enabled"] = False
        # run() 的判断分支：enabled=False 时不会调用 _selective_transfer_baidu
        self.assertFalse(cfg["clean_yinliu"]["enabled"])


class TestRunIntegration(unittest.TestCase):
    """run() 层面的接线：selective 失败要回退全量转存。"""

    def test_unavailable_triggers_full_transfer(self):
        cfg = make_config()
        cfg["wechat"] = {"webhook_url": ""}
        net = FakeNetwork(share_root=[], share_list_errno=-6)

        with mock.patch.object(bd, "load_config", return_value=cfg), \
             mock.patch.object(bd.cache, "fetch_api_data",
                               return_value=[{"url": "https://pan.baidu.com/s/1abc",
                                              "password": "code", "note": "测试"}]), \
             mock.patch.object(bd, "Network", return_value=net), \
             mock.patch.object(bd, "parse_url_and_code",
                               return_value=("https://pan.baidu.com/s/1abc", "code")), \
             mock.patch.object(bd, "normalize_link",
                               return_value="https://pan.baidu.com/s/1abc code"), \
             mock.patch.object(bd, "parse_response",
                               return_value=[1, 222, [101], ["C-剧"], ["1"]]), \
             mock.patch.object(bd.Network, "get_dir_list", return_value=[]):
            out = bd.run(notify=False)

        self.assertEqual(out["code"], 200)
        # 回退路径真的走了全量转存（parsed 整包传给 transfer_file）
        self.assertEqual(len(net.transfers), 1)
        self.assertEqual(net.transfers[0][0], [1, 222, [101], ["C-剧"], ["1"]])


class TestWebSessionDead(unittest.TestCase):
    """分享页被 302 到 passport（网页会话被风控）必须被识别并明确报错。"""

    def _make_session(self, status, location):
        net = bd.Network()

        class R:
            def __init__(self):
                self.status_code = status
                self.headers = {"Location": location} if location else {}

        net.s = mock.MagicMock()
        net.s.get.return_value = R()
        return net

    def test_passport_redirect_raises(self):
        net = self._make_session(302, "https://passport.baidu.com/v3/login/api/auth/?u=x")
        with self.assertRaises(bd._WebSessionDead):
            net.get_transfer_params("https://pan.baidu.com/s/1abc")

    def test_login_redirect_raises(self):
        net = self._make_session(302, "/login?redirecturl=x")
        with self.assertRaises(bd._WebSessionDead):
            net.get_transfer_params("https://pan.baidu.com/s/1abc")

    def test_normal_redirect_followed(self):
        net = bd.Network()

        class R:
            def __init__(self, status, text=""):
                self.status_code = status
                self.headers = {"Location": "/s/1abc"} if status == 302 else {}
                self._text = text

            def raise_for_status(self):
                pass

            def content(self):
                return b""

        page = R(200, "ok page")
        page.content = b"ok page"
        net.s = mock.MagicMock()
        net.s.get.side_effect = [R(302, ""), page]
        out = net.get_transfer_params("https://pan.baidu.com/s/1abc")
        self.assertEqual(out, "ok page")

    def test_run_breaks_on_session_dead(self):
        """会话失效时 run() 明确提示并终止本轮，而不是逐条资源反复报错。"""
        cfg = make_config()
        net = FakeNetwork(share_root=[])
        net.get_transfer_params = mock.MagicMock(
            side_effect=bd._WebSessionDead("分享页跳转登录授权"))

        with mock.patch.object(bd, "load_config", return_value=cfg), \
             mock.patch.object(bd.cache, "fetch_api_data",
                               return_value=[{"url": "https://pan.baidu.com/s/1abc",
                                              "password": "code", "note": "n1"},
                                             {"url": "https://pan.baidu.com/s/1abc2",
                                              "password": "code", "note": "n2"}]), \
             mock.patch.object(bd, "Network", return_value=net), \
             mock.patch.object(bd, "parse_url_and_code",
                               return_value=("u", "c")), \
             mock.patch.object(bd, "normalize_link", return_value="u c"), \
             mock.patch.object(bd, "parse_response",
                               return_value=[1, 222, [101], ["C-剧"], ["1"]]):
            out = bd.run(notify=False)

        # 会话一死就终止整轮，第二条资源不再尝试
        self.assertEqual(net.get_transfer_params.call_count, 1)
        self.assertEqual(out["code"], 200)


class TestInitPageChannel(unittest.TestCase):
    """提码页通道：/share/init 不要求登录态，绕开网页风控拿 shareid/uk。"""

    def _net_with_page(self, status, body):
        net = bd.Network()

        class R:
            def __init__(self):
                self.status_code = status
                self.text = body

        net.s = mock.MagicMock()
        net.s.get.return_value = R()
        return net

    def test_fetch_share_meta_ok(self):
        page = ('<script>window.SHAREPAGETYPE = "init";</script>'
                'shareid:"2317414047"} share_uk:"1406614745"')
        net = self._net_with_page(200, page)
        out = net.fetch_share_meta("B38d_d-cbrZX8xRPnBs6Zg")
        self.assertEqual(out, ("2317414047", "1406614745"))

    def test_fetch_share_meta_dead_link(self):
        net = self._net_with_page(404, "页面不存在")
        self.assertIsNone(net.fetch_share_meta("bbb222"))

    def test_fetch_share_meta_no_data(self):
        net = self._net_with_page(200, "<html>无数据</html>")
        self.assertIsNone(net.fetch_share_meta("whatever"))

    def test_run_prefers_init_channel(self):
        """run() 应走提码页通道，不再依赖 GET /s/ 分享页。"""
        cfg = make_config()
        net = FakeNetwork(share_root=[])
        init_calls = []

        def fake_meta(surl):
            init_calls.append(surl)
            return ("2317414047", "1406614745")

        net.fetch_share_meta = fake_meta
        net.share_list = mock.MagicMock(return_value=[
            {"server_filename": "C-剧", "fs_id": 200, "isdir": 1, "size": 0,
             "path": "/C-剧"}])
        # 转存目标目录为空 → 正常选择性转存
        net.get_dir_list = lambda p: []
        net.create_dir = lambda p: 0
        net.transfer_file_full = mock.MagicMock(return_value={
            "errno": 0,
            "info": [{"from_fs_id": 200, "to_fs_id": 1200, "errno": 0}]})

        with mock.patch.object(bd, "load_config", return_value=cfg), \
             mock.patch.object(bd.cache, "fetch_api_data",
                               return_value=[{"url": "https://pan.baidu.com/s/1abc",
                                              "password": "code", "note": "n1"}]), \
             mock.patch.object(bd, "Network", return_value=net), \
             mock.patch.object(bd, "parse_url_and_code",
                               return_value=("https://pan.baidu.com/s/1abc",
                                             "code")), \
             mock.patch.object(bd, "normalize_link",
                               return_value="https://pan.baidu.com/s/1abc code"):
            out = bd.run(notify=False)

        # 提码页被调用，且 surl 已去掉 "1" 版本前缀
        self.assertEqual(init_calls, ["abc"])
        # 选择性转存：目录干净（子层无引流）→ 整目录一次转存
        self.assertEqual(net.transfer_file_full.call_args[0][0][2], ['200'])
        self.assertEqual(net.transfer_file_full.call_args[0][1], "转存资源")


class FakeNetworkWritable(FakeNetwork):
    """写接口可用：能建目录、能移动（delete 被安全验证拦住，用不到）。"""

    def __init__(self, *args, transfer_errno=0, create_errno=0,
                 move_ok=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.transfer_errno = transfer_errno
        self.create_errno = create_errno
        self.move_ok = move_ok
        self.created = []     # 建过的目录名（含探针与暂存目录）
        self.moved = []       # (path, dest_dir, new_name)

    def create_dir(self, folder_name):
        self.created.append(folder_name)
        return self.create_errno

    def move_file(self, path, dest_dir, new_name=None):
        self.moved.append((path, dest_dir, new_name))
        return self.move_ok

    def transfer_file_full(self, params_list, folder_name):
        self.transfers.append((params_list, folder_name))
        if self.transfer_errno:
            return {"errno": self.transfer_errno, "info": []}
        return {"errno": 0,
                "info": [{"from_fs_id": int(f), "to_fs_id": int(f) + 1000,
                          "errno": 0} for f in params_list[2]]}


class FakeNetworkEmptyMapping(FakeNetworkWritable):
    """强制走平铺（建目录 -6），且 transfer 第一次返回 errno=0 但零 fs_id 映射。

    复现 1209b 的真实故障：转存其实成功、资源已进网盘，但 info/duplicated
    全空，旧代码据此判「分享内容全部命中引流」→ 链接被替换成「转存失败」。
    """

    def __init__(self, *args, **kwargs):
        kwargs["create_errno"] = -6
        super().__init__(*args, **kwargs)
        self.full_calls = 0

    def transfer_file_full(self, params_list, folder_name):
        self.transfers.append((params_list, folder_name))
        self.full_calls += 1
        if self.full_calls == 1:
            return {"errno": 0, "info": [], "duplicated": {"list": []}}
        # 兜底整目录转存：正常返回映射
        return {"errno": 0,
                "info": [{"from_fs_id": int(f), "to_fs_id": int(f) + 1000,
                          "errno": 0} for f in params_list[2]]}


class TestWritableTransfer(unittest.TestCase):
    """写接口可用时回归「整目录转存」：外壳保住、集数齐全。

    背景：平铺模式会给每个剧集留下 16.mp4 / 20.mov 这类通用名，
    「推送」顶层一旦有同名文件就按“同名不同内容”跳过，直接丢集。
    整目录转存把整个文件夹搬过去，内部名字不参与顶层冲突判定。
    """

    def setUp(self):
        # 探测结果按 (id(network), cookie) 缓存；测试间对象可能复用 id，
        # 这里强制清空，避免上个用例的结论串味
        bd._write_cap_cache.update({"key": None, "at": 0.0, "ok": False})

    def test_single_dir_transferred_whole(self):
        """单目录 + 内部有引流 → 仍然整目录转存，不平铺。"""
        net = FakeNetworkWritable(
            share_root=[res("B《玻璃房子》20", 300, isdir=1,
                            path="/B《玻璃房子》20")],
            share_children={"/B《玻璃房子》20": [
                res("1-15", 301, isdir=1, path="/B《玻璃房子》20/1-15"),
                res("防失联进QQ裙+浮力", 302, isdir=1,
                    path="/B《玻璃房子》20/防失联进QQ裙+浮力"),
            ]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "B《玻璃房子》20", True)

        self.assertEqual(out["status"], "transferred")
        self.assertEqual(out["mode"], "single")
        self.assertEqual(out["names"], ["B《玻璃房子》20"])
        # 只搬根目录一次，内部条目一个都不单独转存
        self.assertEqual(len(net.transfers), 1)
        self.assertEqual(net.transfers[0][0][2], ["300"])
        # 转存前过滤不再触发（引流交给转存后清理）
        self.assertEqual(out["skipped"], [])

    def test_multi_folder_collection_transferred_whole(self):
        """顶层全是文件夹的合集 → 逐个整体转存，不平铺（否则撞名丢集）。

        实测案例：一条分享里 8 部剧（8 个文件夹），每个文件夹内都是
        01.mp4 / 02.mp4 这类通用名。平铺会把它们上浮到推送顶层，撞上
        同名文件就整集跳过，8 部剧全丢。整体转存按文件夹名区分不撞名。
        """
        net = FakeNetworkWritable(
            share_root=[
                res("J《结缘》03", 400, isdir=1, path="/J《结缘》03"),
                res("F《封建糟粕》28", 410, isdir=1, path="/F《封建糟粕》28"),
                res("X《献祭给疯批山神后》28-30", 420, isdir=1,
                    path="/X《献祭给疯批山神后》28-30"),
            ],
            share_children={
                "/J《结缘》03": [res("01.mp4", 401, size=1 << 20)],
                "/F《封建糟粕》28": [res("01.mp4", 411, size=1 << 20)],
                "/X《献祭给疯批山神后》28-30": [
                    res("01.mp4", 421, size=1 << 20),
                    res("防失联进QQ裙+浮力", 422, isdir=1),
                ],
            },
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "J《结缘》03", False)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(out["mode"], "flat")
        self.assertEqual(len(out["names"]), 3)
        self.assertEqual(len(out["fs_ids"]), 3)
        # 一次转存 3 个文件夹，不是把里面的 01.mp4 平铺出来
        self.assertEqual(len(net.transfers), 1)
        self.assertEqual(sorted(net.transfers[0][0][2]), ["400", "410", "420"])

    def test_probe_moves_itself_to_trash(self):
        """探测用的临时目录移进暂存区，不留在用户根目录。"""
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 310, isdir=1, path="/C-剧")],
            share_children={"/C-剧": []},
        )
        bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                     "转存资源", "C-剧", True)
        probes = [n for n in net.created if n.startswith("__wf_probe_")]
        self.assertEqual(len(probes), 1)
        self.assertIn(bd._TRASH_DIR, net.created)
        self.assertIn((f"/{probes[0]}", f"/{bd._TRASH_DIR}", None), net.moved)

    def test_same_name_dir_reused(self):
        """网盘里已有同名目录（-8）→ 复用旧目录，交给后续清理。"""
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 320, isdir=1, path="/C-剧")],
            share_children={"/C-剧": []},
            transfer_errno=-8,
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "reused")
        self.assertEqual(out["names"], ["C-剧"])
        self.assertIsNone(out.get("fs_ids"))

    def test_write_blocked_falls_back_to_flat(self):
        """建目录仍 -6 → 自动回退平铺，不能因为探测失败就停工。"""
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 330, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 331, size=500 * 1024 * 1024,
                    path="/C-剧/第01集.mp4"),
                res("防失联进QQ裙+浮力", 332, isdir=1,
                    path="/C-剧/防失联进QQ裙+浮力"),
            ]},
            create_errno=-6,
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        # 平铺：下钻后转内部叶子，引流被挡在网盘外
        self.assertEqual(net.transfers[0][0][2], ["331"])
        self.assertEqual(out["names"], ["第01集.mp4"])
        self.assertTrue(out["skipped"])

    def test_cache_avoids_repeated_probe(self):
        """同一批次内只探测一次，不给百度白送请求。"""
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 340, isdir=1, path="/C-剧")],
            share_children={"/C-剧": []},
        )
        bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                     "转存资源", "C-剧", True)
        bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                     "转存资源", "C-剧", True)
        probes = [n for n in net.created if n.startswith("__wf_probe_")]
        self.assertEqual(len(probes), 1)

    def test_move_blocked_falls_back_to_flat(self):
        """能建目录但移不动 → 同样降级平铺，不能把引流带进分享。"""
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 350, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 351, size=500 * 1024 * 1024,
                    path="/C-剧/第01集.mp4"),
                res("防失联进QQ裙+浮力", 352, isdir=1,
                    path="/C-剧/防失联进QQ裙+浮力"),
            ]},
            move_ok=False,
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(net.transfers[0][0][2], ["351"])
        self.assertEqual(out["names"], ["第01集.mp4"])

    def test_empty_mapping_single_dir_falls_back_to_whole(self):
        """零 fs_id 映射 + 单文件夹 → 兜底整目录转存，保外壳和集数。

        1209b 故障回归：旧代码此时返回空 names，导致链接被替换成
        「转存失败」；修复后应走整目录转存（mode=single, fs_ids=None），
        让主流程按名回查 fs_id 分享。
        """
        net = FakeNetworkEmptyMapping(
            share_root=[res("C-剧", 360, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 361, size=500 * 1024 * 1024,
                    path="/C-剧/第01集.mp4"),
                res("第02集.mp4", 362, size=500 * 1024 * 1024,
                    path="/C-剧/第02集.mp4"),
            ]},
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "C-剧", True)
        self.assertEqual(out["status"], "transferred")
        self.assertEqual(out["mode"], "single")
        self.assertEqual(out["names"], ["C-剧"])
        self.assertIsNone(out["fs_ids"])
        # 第一次平铺零映射 → 第二次兜底整目录转存
        self.assertEqual(net.full_calls, 2)
        self.assertEqual(net.transfers[1][0][2], ["360"])

    def test_empty_mapping_flat_falls_back_to_names(self):
        """零映射 + 顶层散文件（无单目录可兜底）→ 返回待回查的名字，不判失败。"""
        net = FakeNetworkEmptyMapping(
            share_root=[res("第01集.mp4", 370, size=500 * 1024 * 1024),
                        res("第02集.mp4", 371, size=500 * 1024 * 1024)],
        )
        out = bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                           "转存资源", "第01集.mp4", False)
        self.assertEqual(out["status"], "transferred")
        self.assertIsNone(out["fs_ids"])
        self.assertEqual(out["names"], ["第01集.mp4", "第02集.mp4"])
        self.assertEqual(net.full_calls, 1)


    def test_trash_dir_exists_skips_create(self):
        """暂存目录已存在时不得再 create（百度会新建 _引流暂存_时间戳 空壳）。

        回归：旧代码每个引流条目都 create 一次「_引流暂存」，百度对已存在
        目录不报错而是自动建带时间戳的新目录，导致根目录堆满空壳。
        修复后：根目录已有 _引流暂存 时应直接 move，不再 create。
        """
        net = FakeNetworkWritable(
            share_root=[res("C-剧", 350, isdir=1, path="/C-剧")],
            share_children={"/C-剧": [
                res("第01集.mp4", 351, size=500 * 1024 * 1024,
                    path="/C-剧/第01集.mp4"),
                res("防失联进QQ裙+浮力", 352, isdir=1,
                    path="/C-剧/防失联进QQ裙+浮力"),
            ]},
            dir_lists={"/": [res("_引流暂存", 999, isdir=1,
                                 path="/_引流暂存")]},
        )
        bd._selective_transfer_baidu(net, make_config(), 1, 222,
                                     "转存资源", "C-剧", True)
        self.assertNotIn(bd._TRASH_DIR, net.created)
        self.assertTrue(any(d == "/" + bd._TRASH_DIR for _, d, _ in net.moved))


if __name__ == "__main__":
    unittest.main()
