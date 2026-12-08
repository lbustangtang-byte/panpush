#!/usr/bin/env python3
"""百度 Cookie 换新后的写权限验收。

用法（新 Cookie 写入 .env 的 BAIDU_COOKIE 之后）：
    .venv/bin/python tools/retest_baidu_write.py

只做只读探测 + 两个写探针（都作用在不存在的路径上，不会误删真实文件）：
  - delete 一个不存在的路径：errno 0 / 12 = 接口活了（文件不存在也算通）
  - create 一个探针目录：errno 0 才是真建成功，成功后立即删掉
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from adapters.baidu import Network  # noqa: E402
from core.config import load_config  # noqa: E402

PROBE = "__wf_probe_delete_me__"


def main():
    cfg = load_config()["baidu"]
    cookie = (cfg.get("cookie") or "").strip()
    if not cookie:
        print("✗ .env 里的 BAIDU_COOKIE 为空")
        return 1
    print(f"Cookie 长度 {len(cookie)}，含 BDUSS={'BDUSS' in cookie}，"
          f"含 STOKEN={'STOKEN' in cookie}")

    n = Network()
    n.headers["Cookie"] = cookie
    tok = n.get_bdstoken()
    if isinstance(tok, int):
        print(f"✗ bdstoken 获取失败 errno={tok}")
        return 1
    n.bdstoken = tok
    print(f"bdstoken: {tok[:6]}…（{len(tok)} 位）")

    # ① 读：列目录，确认 Cookie 本身有效
    rows = n.get_dir_list("/推送")
    if isinstance(rows, int):
        print(f"✗ 列目录失败 errno={rows}")
        print("  可能原因：Cookie 无效，或 bdstoken 与账号不匹配（同账号一般不变）")
        print("  若是换了账号，需要同时更新 BAIDU_BDSTOKEN")
        return 1
    print(f"① 读权限 OK：/推送 共 {len(rows)} 项")

    # ② 写-删：删一个不存在的路径
    j = n._filemanager("delete", [f"/推送/{PROBE}"])
    e = j.get("errno")
    verdict = {
        0: "接口活了（路径不存在也返回成功）",
        12: "接口活了（路径不存在）",
        -6: "仍被风控（功能级封禁，与 Cookie 无关）",
        -9: "路径不存在，但接口可用",
    }.get(e, "未知")
    print(f"② 删除探针 errno={e} → {verdict}")

    # ③ 写-建：建一个探针目录，成功后删除
    c = n.create_dir(PROBE)
    print(f"③ 建目录探针 errno={c} → "
          f"{'可用' if c == 0 else '仍被风控' if c == -6 else '其他错误'}")
    if c == 0:
        d = n.delete_file(f"/{PROBE}")
        print(f"   探针目录已清理: {d}")

    print("\n" + "=" * 46)
    if e in (0, 12) or c == 0:
        print("结论：写接口已恢复 → 方案 1（整目录转存保外壳 + 删引流）可以做")
    else:
        print("结论：写接口仍封 → 换 Cookie 无效，是 IP 段问题，必须换住宅 IP")
    return 0


if __name__ == "__main__":
    sys.exit(main())
