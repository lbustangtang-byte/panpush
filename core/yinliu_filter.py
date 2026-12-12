"""引流文件识别。

区分策略：
  ① 精确匹配（最高优先级）：文件名与 EXACT_YINLIU_NAMES 完全相等即判为引流。
                            不走正则、不看体积，用于兜底指定的固定引流文件。
  ② 保守模式（默认）：文件名命中引流关键词（正则包含匹配）才判为引流。
                      体积和后缀仅用于"置信度"提示，不单独触发删除。
  ③ 激进模式：无关键词但"小体积 + PDF/图片后缀"也判为引流。
              可能误伤正经资料里的小文档，谨慎开启。

这样设计的原因：
  - 正经资料里也有 PDF/图片，但文件名不会叫 "微信加我.pdf"
  - 引流文件的核心特征是文件名带引流关键词（微信/QQ/关注/密码/加群…）
  - 部分固定引流文件名太宽泛，只能用精确匹配，避免误伤同名资料
"""
import os
import re


DEFAULT_KEYWORDS = [
    "微信", "vx:", "vx：", "v信", "vxin", "wx:", "wechat",
    "qq群", "加群", "群号", "qq:", "qq：", "qq号",
    "关注", "公众号", "扫码", "二维码", "加好友", "添加好友", "加个好友",
    "福利", "免费领取", "领取", "解压密码", "获取密码", "资源密码",
    "联系", "咨询", "私信", "+v", "+V", "加v", "加V",
    "引流", "推广", "官方店", "官方号",
    "免责声明", "仅供学习", "版权归", "作者微信", "作者qq",
    "点击获取", "点击领取", "网盘群", "资源群",
    "分享后", "关注后", "私信发", "发送", "回复关键词",
    "永久更新", "每天更新", "持续更新",
    "不要白嫖", "白嫖", "支持一下",
    # ── 2026-10-14 追加：实测漏网的高频引流词 ──────────────────────
    # 案例：转存「王朝霞」教辅时目录里残留
    #   「夸克资料分享群E.png」「资料导航库在线表格（每日更新）.jpg」
    # 原关键词库只认「QQ群/加群/网盘群/资源群」，漏掉了这些变体。
    "分享群", "资料群", "导航库", "资料导航", "在线表格",
    "资料库", "资源库", "更多资料", "更多资源", "获取资料",
    "群文件", "进群", "入群", "交流群", "学习群", "粉丝群",
    "客服", "小编", "站长", "整理不易", "整理分享",
    # ── 2026-12-08 追加：防失联话术 ────────────────────────────────
    # 实测案例（迅雷「F-《分寸之外》」一类资源里）：
    #   防失联进QQ裙+浮力 / 防失联进乐开花 V群 / 裙满加：xxx 拉进裙
    #   / 防失联V裙.jpg
    # 旧词库只有「qq群/进群/加群」，对方把「群」写成「裙」、「福利」写成
    # 「浮力」，三个特征全绕过去了，一轮扫 70 个文件删 0 个。
    # 「防失联」本身是纯引流话术，正经剧集不会这么起名。
    "防失联", "失联", "备用群", "拉进", "群满", "v群", "q群",
]

# 精确匹配名单（2026-10-11 追加）：只有文件名与下列名称「完全相等」时才判为引流。
# 注意：不走正则/关键词包含匹配，避免误伤同名资料
# （如「OPC创作平台使用教程.pdf」不会命中，因为文件名不等于「OPC创作平台.jpg」）。
EXACT_YINLIU_NAMES = [
    "更多资源.txt",
    "流量变现平台.jpg",
    "OPC创作平台.jpg",
    "tg频道.png",
]

# 「空目录话术」关键词（2026-10-29 追加）。
# 实测案例：转存「死亡回忆录」时，原作者在资源目录里放了一个**空文件夹**：
#     先保存，在观看避免被和谐
# 里面什么都没有，纯粹骗你点开、加他的号。这类目录名不含「微信/QQ」等词，
# 旧规则完全漏判，于是原样出现在我们分享出去的链接里，等于替对方导流。
# 判定必须叠加「目录为空」这个硬条件，非空目录一律不因名字删除，
# 避免重演「一次误删 173 个正课」的事故。
DIR_BAIT_KEYWORDS = [
    "先保存", "先转存", "先收藏", "先下载",
    "避免被和谐", "防止和谐", "防和谐", "避免和谐",
    "避免失效", "防止失效", "防失效", "避免被删",
    "必看", "一定要看", "观看前", "看前必读",
    # 「河蟹」是「和谐」的谐音，实测被用来绕关键词：
    #   「若河蟹 没有了请看别的盘」—— 空目录，纯粹把人往他自己的盘里引
    "河蟹", "屏蔽了", "被屏蔽",
    "别的盘", "其他盘", "另的盘", "另一个盘", "换盘",
    "请看别的", "去看别的",
]

# 弱关键词（2026-10-29 追加）：谐音/口语话术，**只在「小文件 + 图片/文本」上生效**。
# 实测案例（同一资源目录下）：
#     追剧浮力.jpg / 追剧浮力(1).jpg      ←「浮力」=「福利」
#     不会解压的看这里！！.txt            ← 教你解压，正文一定是加微信
# 这些词在正经资料里也常见（《浮力原理》《看这里》），
# 若不加体积+后缀限制会误删正课 —— 之前误删 173 个正课就是这么来的。
WEAK_KEYWORDS = [
    "浮力", "福利姬",
    "不会解压", "解压教程", "解压看这里", "看这里",
    "河蟹", "和谐",
]

DEFAULT_EXTENSIONS = [
    ".txt", ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif",
    ".bmp", ".doc", ".docx",
]

# ── 谐音归一化（2026-12-08 追加）────────────────────────────────
# 引流方最常用的绕词手段就是把字写成谐音：
#   「群」→「裙」  「福利」→「浮力」  「微信」→「薇信/威信/徽信」
# 只在「匹配前」把名字还原成标准写法，文件本身不重命名、不落盘。
# 必须成对替换（裙→群 而不是把「裙」当关键词），否则「连衣裙」这种正常
# 标题会误伤；还原之后仍然要靠「进群 / 加群 / qq群」这些组合词才命中。
#
# 分两组的原因：「浮力→福利」不能进强匹配。用户盘里有正经的
# 「浮力大合集🥩」这类内容目录，而「福利」本身是强关键词，
# 一旦还原就会把整个合集当广告删掉。所以它只用于「小文件+图片/文本」的
# 弱关键词判定（那种场景下浮力图基本都是引流图）。
_STRONG_HOMOPHONE = [
    ("薇信", "微信"), ("威信", "微信"), ("徽信", "微信"), ("维信", "微信"),
    ("扣扣", "QQ"),
    ("裙", "群"), ("羣", "群"), ("囷", "群"),
]
_WEAK_HOMOPHONE = [
    ("浮力", "福利"),
]


def normalize_for_match(name, weak=False):
    """把谐音写法还原成标准词，仅用于关键词匹配。

    Args:
        weak: True 时额外还原「浮力→福利」。只给弱关键词判定用，
              不要用于强匹配，否则「浮力大合集」会被当成广告。
    """
    s = str(name or "")
    pairs = _STRONG_HOMOPHONE + (_WEAK_HOMOPHONE if weak else [])
    for src, dst in pairs:
        if src in s:
            s = s.replace(src, dst)
    return s

DEFAULT_MAX_SMALL_FILE_BYTES = 5 * 1024 * 1024

# ── 自己的联系方式（2026-10-18 追加）──────────────────────────────
# 场景：转存来的资料，文件名末尾常挂原作者的引流尾巴，例如
#     43 《风筝》【更多好课加微信z13492263】.pdf
# 这些是正课，不能删。处理方式是「把别人的号改成自己的号」：
#     43 《风筝》【更多好课加微信your_contact】.pdf
# 既保住内容，又把流量导到自己这里。
DEFAULT_MY_CONTACT = "your_contact"

# 匹配「微信/vx/QQ + 账号」。(?:号|群)? 用于吃掉「微信号」「QQ群」里的字；
# 账号部分限定为字母数字串，因此「微信公众号」「微信支付」这类中文词组不会误匹配。
_CONTACT_RE = re.compile(
    r"((?:微信|wechat|vxin|v信|vx|wx|扣扣|qq)\s*(?:号|群)?\s*[:：=]?\s*)"
    r"([A-Za-z0-9][A-Za-z0-9_-]{4,19})",
    re.IGNORECASE)

# ── 广告尾巴剥离 ────────────────────────────────────────────────
# 事故背景：转存「邵鑫合集」时一次误删 173 个正课文件，原因就是整个文件名
# 直接做关键词匹配，命中「微信」后把整节课删掉了。
# 新逻辑：先摘掉被【】[]（）包裹的片段，只在剥离后的主体上判定引流。
# 只认【】[]（）() 四类包裹符 —— 书名号《》是正课标题常用符号，
# 若当包裹符会把《风筝》这类标题本身摘掉。
_AD_WRAPPER_RE = re.compile(r"[【\[（(]([^【\[\]（）()]{1,60})[】\]）)]")

# 包裹片段里出现这些词 → 认为该片段是广告尾巴
_AD_WRAPPER_HINT_RE = re.compile(
    r"(微信|wechat|vx|v信|vxin|qq|加群|群号|二维码|扫码|关注|公众号|"
    r"领取|福利|免费|更多好课|更多资源|更多资料|加好友|添加好友|联系|咨询|"
    r"私信|密码|进群|入群|客服|小编|站长|资料|资源)",
    re.IGNORECASE)


def _compile_patterns(keywords):
    escaped = [re.escape(k) for k in keywords]
    return re.compile("|".join(escaped), re.IGNORECASE)


def strip_ad_wrappers(name):
    """剥离文件名里被【】[]（）包裹的片段。

    Returns:
        (主体名, 被剥离的片段列表)
    """
    if not name:
        return "", []
    segs = _AD_WRAPPER_RE.findall(name)
    main = _AD_WRAPPER_RE.sub("", name)
    return main, segs


def rewrite_contact(name, my_contact=None):
    """把文件名里的他人联系方式替换成自己的号。

    只改「微信/vx/QQ 后面那个账号串」，其余文字原样保留，
    因此正课标题（如「43 《风筝》」）不会被动到。

    Args:
        name: 文件名或路径
        my_contact: 自己的号，None 则用 DEFAULT_MY_CONTACT

    Returns:
        改写后的 basename；无需改写（没匹配到 / 已经是自己的号）则返回 None
    """
    if not name:
        return None
    my = (my_contact or DEFAULT_MY_CONTACT or "").strip()
    if not my:
        return None
    base = os.path.basename(name)

    def _sub(m):
        prefix, account = m.group(1), m.group(2)
        if account == my:
            return m.group(0)
        return prefix + my

    new_base, n = _CONTACT_RE.subn(_sub, base)
    if n == 0 or new_base == base:
        return None
    return new_base


def match_empty_dir_bait(name, keywords=None):
    """判断「空目录」是否为引流占位目录。

    仅当调用方已确认该目录内没有任何子项时调用。
    命中 DIR_BAIT_KEYWORDS，或命中普通引流关键词（如目录名叫「加微信xxx」），
    都判为引流；非空目录不会走到这里，因此不会误删正课。

    Returns:
        (is_bait, reason)
    """
    if not name:
        return False, ""
    base = os.path.basename(str(name).rstrip("/"))
    if not base:
        return False, ""
    # 空目录也吃谐音：「防失联进QQ裙」这种一字之差的写法同样要认出来。
    base_norm = normalize_for_match(base)

    for kw in DIR_BAIT_KEYWORDS:
        if kw and (kw in base or kw in base_norm):
            return True, f"空目录引流话术 '{kw}'"

    kws = DEFAULT_KEYWORDS if keywords is None else keywords
    for kw in kws or []:
        if kw and (kw in base or kw in base_norm):
            return True, f"空目录命中关键词 '{kw}'"

    return False, ""


def match_yinliu(name, size=0,
                 keywords=None, extensions=None,
                 max_small_file_bytes=DEFAULT_MAX_SMALL_FILE_BYTES,
                 extra_excludes=None,
                 aggressive_ext_check=False):
    """判断一个文件是否为引流文件。

    默认保守：只有关键词命中才判引流，后缀+体积单独不触发。

    Args:
        name: 文件名（含或不含路径均可）
        size: 文件大小（字节），0 或 None 视为未知
        keywords: 自定义关键词列表，None 用默认
        extensions: 自定义后缀列表（仅激进模式生效）
        max_small_file_bytes: 小文件阈值
        extra_excludes: 额外排除关键词（如自己的引流 PDF 名）
        aggressive_ext_check: True 启用激进模式（小体积+后缀也删），默认 False

    Returns:
        (is_yinliu, matched_reason)
    """
    if not name:
        return False, ""

    base_name = os.path.basename(name)
    # 谐音还原：只用于下面的关键词判定，base_name 本身保持不变。
    base_norm = normalize_for_match(base_name)

    if extra_excludes:
        for excl in extra_excludes:
            if excl and excl in base_name:
                return False, ""

    if keywords is None:
        keywords = DEFAULT_KEYWORDS

    # 视频文件不因「福利/浮力」二字判引流（2026-12-09 误删修复）。
    # 正剧特辑常叫「中秋福利.mp4」「XX福利番外.mp4」，这是正片不是广告；
    # 真正的引流图/ txt 靠「福利」+小文件后缀在 ③.5 弱判定里抓，视频不在此列。
    # 只针对视频后缀豁免这两个词，其余关键词（防失联/群满/加微信…）照常生效。
    _video_exts = {".mp4", ".mkv", ".mov", ".avi", ".ts", ".flv",
                   ".wmv", ".m4v", ".rmvb", ".webm", ".m2ts"}
    if os.path.splitext(base_name)[1].lower() in _video_exts:
        keywords = [k for k in keywords if k not in ("福利", "浮力")]

    if extensions is None:
        extensions = DEFAULT_EXTENSIONS
    # 配置里没写 max_small_file_bytes 时要回退默认值，
    # 而不是把 None 传下去导致 ③.5 弱关键词判定永远失效。
    if max_small_file_bytes is None:
        max_small_file_bytes = DEFAULT_MAX_SMALL_FILE_BYTES

    # ① 精确匹配名单：文件名与 EXACT_YINLIU_NAMES 完全相等才判为引流
    #    不走正则、不看体积，精确命中即删。
    if base_name in EXACT_YINLIU_NAMES:
        return True, f"精确匹配 '{base_name}'"

    # ② 关键词匹配：先在「剥离广告包裹后的主体」上判定。
    #    主体干净、只有包裹片段像广告的（43 《风筝》【更多好课加微信xxx】），
    #    判为「正课 + 广告尾巴」→ 不删，交给 rename 把号改成自己的。
    kw_pattern = _compile_patterns(keywords)
    # 先去掉扩展名再剥离包裹片段：
    # 【加微信xxx领资料】.png 若带着扩展名一起剥离，主体会剩 ".png"
    # （splitext 对 ".png" 返回 (".png","")，判不出空），纯广告文件就漏网了。
    base_root, _ = os.path.splitext(base_name)
    main_name, segs = strip_ad_wrappers(base_root)
    kw_match_main = kw_pattern.search(normalize_for_match(main_name or ""))

    if kw_match_main:
        return True, f"关键词命中 '{kw_match_main.group(0)}'"

    if segs and main_name.strip():
        if any(_AD_WRAPPER_HINT_RE.search(s) for s in segs):
            return False, ""

    # ③ 兜底：对完整文件名匹配（无包裹的、或剥完为空的纯广告名）
    kw_match = kw_pattern.search(base_norm)

    if kw_match:
        reason = f"关键词命中 '{kw_match.group(0)}'"
        return True, reason

    # ③.5 弱关键词：谐音/口语话术，只在「小文件 + 图片/文本」上生效。
    #   「浮力」=「福利」、「河蟹」=「和谐」、「不会解压的看这里」= 引流 txt。
    #   这些词在正经资料里也会出现（《浮力原理》物理课件），
    #   所以必须叠加体积与后缀两个条件，否则会误删正课 —— 这是坏过的。
    size_val = size or 0
    if size_val and max_small_file_bytes and size_val <= max_small_file_bytes:
        ext = os.path.splitext(base_name)[1].lower()
        if ext in (extensions or DEFAULT_EXTENSIONS):
            for kw in WEAK_KEYWORDS:
                # 原名与谐音还原后的名字都试一遍：
                # 原名命中「浮力」，还原名命中「福利」。
                if kw and (kw in base_name or kw in normalize_for_match(base_name, weak=True)):
                    return True, f"谐音/话术 '{kw}'（小文件 {ext}）"

    # ④ 激进模式：小体积 + 后缀
    if aggressive_ext_check:
        ext = os.path.splitext(base_name)[1].lower()
        if ext in extensions and size_val < max_small_file_bytes:
            return True, f"激进模式: 小体积 {ext}（{size_val} bytes）"

    return False, ""
