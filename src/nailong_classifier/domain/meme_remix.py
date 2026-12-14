from __future__ import annotations

import hashlib
import re
from dataclasses import replace

from .milk_fortune import MilkFortune

# 自动赐名专用的短梗。每条保留一个能单独念的梗点，给角色名留两个字。
MILK_NAME_MEME_SEEDS = (
    "摸鱼冠军", "摸鱼满级", "假装工位", "当场下班", "下班起飞",
    "带薪发呆", "带薪吃瓜", "周一勿扰", "周五复活", "先去吃饭",
    "饭点闪现", "一口炫完", "鸡腿告急", "鸡腿自由", "奶茶续命",
    "空碗等饭", "碗里开会", "端碗报到", "泡面开光", "加餐有门",
    "开饭本人", "干饭赴约", "干饭打卡", "骨头留我", "汤底归我",
    "外卖到了", "甜品归我", "先吃再说", "鸡腿归案", "烤肠警长",
    "当场宕机", "光速重启", "网线松了", "补丁没打", "信号出走",
    "电量告急", "用爱发电", "偷偷充电", "带宽饿了", "硬盘做梦",
    "缓存了我", "云端打盹", "妙手回车", "退格仙人", "一键咕咕",
    "撤回大师", "发送失败", "消息漂流", "加载中呢", "人机勿扰",
    "正在缓冲", "离线营业", "本地上线", "当场掉线", "版本回锅",
    "重试成功", "重启人格", "半夜更新", "主机呼噜", "左键失灵",
    "右键许愿", "真机上火", "按键逃跑", "打字走神", "自动复读",
    "专业潜水", "悄悄围观", "当场吃瓜", "瓜皮警报", "瓜田巡逻",
    "猫猫祟祟", "电子木鱼", "仰卧摆烂", "丝滑躺平", "又躺平了",
    "今天别卷", "故作高深", "迷之自信", "防御拉满", "眼神清澈",
    "战术后仰", "反向冲刺", "原地转圈", "悄悄内卷", "闭眼乱蒙",
    "先撤一步", "光速撤退", "跑错片场", "现场静音", "大脑放假",
    "大脑旷工", "拒绝加载", "刚醒还困", "睡着值班", "闭眼上岗",
    "被窝常驻", "被窝封印", "被窝夺舍", "被窝冠军", "枕头成精",
    "晚睡仙人", "早八受害", "闹钟失手", "睡醒再议", "打盹天才",
    "梦里开会", "下课跑路", "点名出逃", "课间充电", "作业出走",
    "玩手机呢", "火速到场", "火速回锅", "咕了又咕", "一秒闪回",
    "出场自带", "全麦静音", "偷开小窗", "坐等散会", "晚点开聊",
    "有事来信", "无事潜水", "别急我急", "别催在做", "脑袋空空",
    "鼓掌路过", "来都来了", "你说啥呱", "一脸问号", "给个台阶",
    "走了又来", "早有预谋", "随地起舞", "打个响指", "乱中有序",
    "装作路过", "全员起立", "霸天到场", "灭建国", "到此一游",
    "真的会谢", "不早说呢", "问题不大", "一声哇哦", "我裂开了",
    "别太离谱", "就这一下", "差点信了", "看热闹呢", "好有道理",
    "一脸无辜", "假装没听", "好怪再看", "先笑为敬", "笑到打嗝",
    "偷来一笑", "懂了一半", "原来如此", "装作听懂", "下次一定",
    "顺手转发", "限时返场", "低调出场", "红牌罚坐", "坐好咯",
    "胡说八道", "造谣未遂", "口袋漏风", "脑门冒泡", "临时加戏",
    "开局走丢", "出门左拐", "拐错弯了", "沙发一号", "板凳常客",
    "小窗嘉宾", "前排观众", "压轴登场", "没我不行", "群里有我",
    "已读乱回", "一秒变脸", "接着奏乐", "抬头看戏", "专业捧哏",
    "气氛选手", "意外入镜", "凑数选手", "一口胡说", "呆若木鸡",
)

# 同组词可以互相搭配，保留两段梗各两个字，再随机抽到奶龙或奶蛙。
_MILK_NAME_MEME_PAIRS = (
    (
        ("光速", "当场", "原地", "反向", "深夜", "突然", "战术", "循环"),
        ("宕机", "重启", "掉线", "缓冲", "空转", "复读", "冒泡", "回锅"),
    ),
    (
        ("带薪", "偷偷", "专业", "限时", "强行", "优雅", "假装", "在线"),
        ("发呆", "摸鱼", "潜水", "吃瓜", "加戏", "摆烂", "赶场", "躺平"),
    ),
    (
        ("鸡腿", "烤肠", "泡面", "奶茶", "外卖", "甜品", "加餐", "夜宵"),
        ("警长", "队长", "保安", "选手", "部长", "大王", "仙人", "代表"),
    ),
    (
        ("被窝", "枕头", "闹钟", "沙发", "工位", "饭桌", "片场", "瓜田"),
        ("常驻", "巡逻", "值班", "报到", "打卡", "挂机", "蹲点", "出逃"),
    ),
    (
        ("先行", "连夜", "即刻", "提前", "准点", "半路", "带头", "低调"),
        ("下班", "收工", "跑路", "散会", "开饭", "退场", "登场", "返场"),
    ),
    (
        ("建国", "霸天", "木鱼", "瓜皮", "咕咕", "大脑", "网线", "键盘"),
        ("告急", "归来", "上线", "放假", "起舞", "失联", "起飞", "营业"),
    ),
)
MILK_NAME_MEME_COMBINATIONS = tuple(
    f"{prefix}{suffix}{character}"
    for prefixes, suffixes in _MILK_NAME_MEME_PAIRS
    for prefix in prefixes
    for suffix in suffixes
    for character in ("奶龙", "奶蛙")
)

# 主动查梗仍展示原词条；这里只约束机器人主动生成的群聊内容。
_AUTO_REMIX_BLOCKLIST = (
    "成人", "色情", "性暗示", "性交", "交配", "强奸", "裸照",
    "自杀", "轻生", "死亡", "去世", "杀人", "尸体", "捕杀", "捅",
    "残疾", "综合征", "精神病", "辱骂", "歧视", "仇恨", "贬义", "地域黑",
    "刻板印象", "地域文化", "身体羞辱", "外貌攻击", "白幼瘦", "未成年人",
    "政治", "战争", "灾难", "伤亡",
)
_PUNCTUATION = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")
_QUOTE_TEMPLATES = {
    "奶龙": (
        "小七让奶龙别碰「{title}」，奶龙问：那能吃吗？",
        "奶龙听完「{title}」点了点头，因为它只听懂了开饭。",
        "「{title}」还没讲完，奶龙已经抱着饭碗坐到第一排了。",
        "奶龙本来想解释「{title}」，但嘴里有鸡腿，现场暂时安全。",
        "奶龙研究了半天「{title}」，最后宣布：大事化鸡腿。",
    ),
    "奶蛙": (
        "奶蛙：我们也算一起经历过「{title}」吧？ 对方：可是我刚进群。",
        "奶蛙看完「{title}」没有说话，只是捧着肚子笑出了下一集。",
        "全网呼叫奶家人：奶蛙又把「{title}」理解成在夸它。",
        "奶蛙摆好姿势等着拍「{title}」，镜头拍的是后面的门。",
        "检测到「{title}」，奶蛙的大眼睛负责围观，肚子负责大笑。",
    ),
}


def safe_for_auto_remix(title: str, summary: str = "") -> bool:
    text = f"{title} {summary}".casefold()
    return bool(title.strip()) and not any(word in text for word in _AUTO_REMIX_BLOCKLIST)


def _stable_index(value: str, size: int, *, salt: str) -> int:
    digest = hashlib.sha256(f"{salt}\0{value}".encode()).digest()
    return int.from_bytes(digest[:4], "big") % size


def meme_character(title: str) -> str:
    """同一个梗稳定落到奶龙或奶蛙，避免名字、语录的人设互相打架。"""
    if "奶蛙" in title and "奶龙" not in title:
        return "奶蛙"
    if "奶龙" in title and "奶蛙" not in title:
        return "奶龙"
    return ("奶龙", "奶蛙")[_stable_index(title, 2, salt="character")]


def remix_quote(title: str) -> tuple[str, str]:
    character = meme_character(title)
    templates = _QUOTE_TEMPLATES[character]
    text = templates[_stable_index(title, len(templates), salt="quote")]
    # speaker 仅用于兼容语录表结构；cnmeme-remix 的署名层会主动隐藏它。
    return text.format(title=title), character


def meme_milk_name(title: str, *, character: str | None = None) -> str:
    compact = _PUNCTUATION.sub("", title).strip()
    character = character if character in _QUOTE_TEMPLATES else meme_character(compact)
    # 有逗号时，梗的包袱通常落在末句；无标点长标题则保留首尾，避免硬截成“然的陀螺”。
    clauses = [part for part in _PUNCTUATION.split(title) if part]
    fragment_source = (clauses[-1] if clauses else compact)
    fragment_source = (
        fragment_source.replace("奶龙", "").replace("奶蛙", "").replace("的", "")
    )
    if len(fragment_source) <= 4:
        fragment = fragment_source
    else:
        fragment = f"{fragment_source[:2]}{fragment_source[-2:]}"
        if fragment[1] == fragment[2]:
            fragment = f"{fragment[:2]}{fragment[3:]}"
    fragment = fragment or "本尊"
    return f"{fragment}{character}"


def remix_fortune(fortune: MilkFortune, *, meme_title: str, identity: str) -> MilkFortune:
    """用一个已缓存的梗改写日签；结果会随整张日签一起落库。"""
    character = (
        fortune.character
        if fortune.character in _QUOTE_TEMPLATES
        else meme_character(meme_title)
    )
    short = meme_milk_name(meme_title, character=character)
    minute = _stable_index(identity, 60, salt="minute")
    hour = 9 + _stable_index(identity, 12, salt="hour")
    if character == "奶龙":
        copy = {
            "headline": f"奶龙听完「{meme_title}」点了点头，因为它只听懂了开饭。",
            "good": f"先把鸡腿抱稳，再围观「{meme_title}」",
            "avoid": f"让奶龙解释「{meme_title}」，它会把重点吃掉",
            "message": f"今天遇到「{meme_title}」别慌，奶龙负责把大事化鸡腿。",
            "lucky_item": "一只没有出现在案发现场的鸡腿",
            "daily_event": (
                f"{hour:02d}:{minute:02d} 左右，小七问起「{meme_title}」，"
                "奶龙将用满嘴食物保持沉默。"
            ),
            "mood": "看起来很懂，其实在等开饭",
        }
    else:
        copy = {
            "headline": f"奶蛙把「{meme_title}」理解成在夸自己，已经摆好姿势了。",
            "good": f"全网呼叫奶家人，一起围观「{meme_title}」",
            "avoid": "告诉奶蛙镜头其实没在拍它",
            "message": f"今天的「{meme_title}」不用解释，奶蛙会替你捧腹大笑。",
            "lucky_item": "一张笑到四肢失去比例的奶蛙图",
            "daily_event": (
                f"{hour:02d}:{minute:02d} 左右，奶蛙会因「{meme_title}」捧腹大笑，"
                "虽然没人知道笑点在哪。"
            ),
            "mood": "大眼睛在看，肚子在笑",
        }
    return replace(
        fortune,
        title=short,
        headline=copy["headline"],
        keyword=meme_title,
        good=copy["good"],
        avoid=copy["avoid"],
        message=copy["message"],
        lucky_item=copy["lucky_item"],
        daily_event=copy["daily_event"],
        mood=copy["mood"],
    )


__all__ = [
    "meme_character",
    "meme_milk_name",
    "remix_fortune",
    "remix_quote",
    "safe_for_auto_remix",
]
