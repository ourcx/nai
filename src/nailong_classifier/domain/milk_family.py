"""奶家族盲盒角色、配对相关度和群聊口头禅；概率集中放置，方便调整。"""

from __future__ import annotations

import re
import secrets
from collections.abc import Sequence
from difflib import SequenceMatcher
from typing import TypeVar

from .flux_roast import FLUX_CASUAL_ROAST_LINES

# 角色来自奶家族参考图、扩容图鉴、108 将奶蛋孵化扩容及隐藏彩蛋（共 109 位）。
FAMILY_CHARACTERS = (
    "奶蛙", "奶蛋", "小奶蛙", "奶鼠", "奶豆", "奶狗", "奶粉", "奶鸡",
    "奶猫", "奶屎", "豆奶", "奶兔", "奶鱼", "奶茶", "奶瓶", "西格玛奶蛙",
    "奶熊", "奶猪", "奶羊", "奶狐", "奶鹿", "奶象", "奶企鹅", "奶龟",
    "奶蛇", "奶章鱼", "奶蟹", "奶鸟", "奶蘑菇", "奶团子", "奶糖", "奶酪",
    "奶圣诞树",
    "奶鸭", "奶鹅", "奶牛", "奶虎", "奶狮", "奶猴", "奶熊猫", "奶柴犬",
    "奶柯基", "奶仓鼠", "奶水豚", "奶海豹", "奶刺猬", "奶鲸鱼", "奶猫头鹰", "奶恐龙",
    "奶鸡腿", "奶布丁", "奶泡芙", "奶可颂", "奶包子", "奶吐司", "奶汉堡", "奶荷包蛋",
    "奶西瓜", "奶草莓", "奶仙人掌", "奶云朵", "奶幽灵", "奶雪人", "奶宇航员", "奶星星",
    "奶露营灯", "奶平安果",
    # 108 位奶山泊扩容：萌兽动物系 +14
    "奶树懒", "奶羊驼", "奶考拉", "奶浣熊", "奶海獭", "奶火烈鸟", "奶变色龙",
    "奶河马", "奶长颈鹿", "奶袋鼠", "奶水母", "奶河豚", "奶蝙蝠", "奶独角兽",
    # 108 位奶山泊扩容：美食甜品系 +14
    "奶火锅", "奶烧烤", "奶饺子", "奶寿司", "奶披萨", "奶薯条", "奶甜甜圈",
    "奶冰淇淋", "奶抹茶", "奶咖啡", "奶泡面", "奶饭团", "奶章鱼烧", "奶芒果",
    # 108 位奶山泊扩容：经典奇遇系 +14
    "奶彩虹", "奶闪电", "奶太阳", "奶月亮", "奶机器人", "奶外星人", "奶魔法师",
    "奶海盗", "奶忍者", "奶骑士", "奶程序员", "奶键盘", "奶耳机", "奶盆栽",
)

FAMILY_CHARACTER_PROFILES: dict[str, str] = {
    "奶蛙": "荷塘顶流气氛组，擅长零帧起手捧腹大笑。",
    "奶蛋": "圆滚滚的初代盲盒，摇一摇能听见含奶声。",
    "小奶蛙": "刚学会蹦跶的小跟班，荷叶占座见习生。",
    "奶鼠": "偷偷藏零食的一把好手，兜里常备半颗奶糖。",
    "奶豆": "绿黄渐变小圆球，看起来什么都没想其实也没想。",
    "奶狗": "摇尾巴迎宾专员，看见谁冒泡都想夸两句。",
    "奶粉": "少见的粉色限定款，脾气软乎乎的很好说话。",
    "奶鸡": "准点报晓的食堂闹钟，主要负责催大家开饭。",
    "奶猫": "高冷但圆润的沙发霸主，偶尔赏脸回一个字。",
    "奶屎": "盘得整整齐齐的抽象代表，笑点永远最清奇。",
    "豆奶": "自带酷酷发型的人形奶友，群聊稳定输出担当。",
    "奶兔": "耳朵竖得比天线还直，专门负责打听群里八卦。",
    "奶鱼": "表面在摸鱼，水下其实也在摸鱼。",
    "奶茶": "全群续命水本尊，三分糖去冰加双份快乐。",
    "奶瓶": "圆肚肚能量补给站，奶气不足时记得来一口。",
    "西格玛奶蛙": "从不回头看爆炸的健身狠蛙，斜眼已开高清档。",
    "奶熊": "抱起来最暖和的重量级成员，冬天出勤率最高。",
    "奶猪": "饭点冲刺冠军，对加餐有着敏锐的直觉。",
    "奶羊": "卷毛软软的慢节奏代表，遇事不急先歇会儿。",
    "奶狐": "尾巴蓬松的机灵鬼，接梗速度全家族前三。",
    "奶鹿": "头顶小鹿角的优雅派，路过总能带点好运。",
    "奶象": "大耳朵听八方，群里谁偷吃鸡腿都瞒不住它。",
    "奶企鹅": "摇摇摆摆的冰川慢步员，走得慢但从不迟到。",
    "奶龟": "自带硬壳的稳健选手，凡事讲究一个慢慢来。",
    "奶蛇": "把自己盘成一圈省电，群里冷场时负责探头。",
    "奶章鱼": "八只脚同时回消息，堪称群聊多线操作大师。",
    "奶蟹": "横着走也不怕撞墙，举着双钳守护自己的午饭。",
    "奶鸟": "消息灵通的树梢情报员，哪有热闹往哪飞。",
    "奶蘑菇": "顶着圆伞安静发呆，雨天最喜欢蹲在角落听雨。",
    "奶团子": "一戳就弹回来的软糯担当，手感全家族第一。",
    "奶糖": "自带甜味缓冲光环，能把尴尬气氛一键化甜。",
    "奶酪": "满身小洞的浓郁选手，越看越让人想吃夜宵。",
    "奶圣诞树": "自带彩灯的节日限定款，一年四季都想给你送礼。",
    "奶鸭": "嘎嘎带节奏的快乐小鸭，走路自带摇摆音效。",
    "奶鹅": "昂首挺胸的池塘巡逻队长，气场两米八。",
    "奶牛": "纯正奶源官方认证，含奶量常年稳定拉满。",
    "奶虎": "表面威风凛凛，其实一给鸡腿就秒变乖巧。",
    "奶狮": "顶着毛茸茸大鬃毛的群聊门面，睡午觉最积极。",
    "奶猴": "上蹿下跳的整活小天才，脑洞永远比群友快半步。",
    "奶熊猫": "顶着黑眼圈还在熬夜刷群，国宝级摸鱼大师。",
    "奶柴犬": "永远咧嘴笑的治愈系搭子，专治上班没精神。",
    "奶柯基": "腿短但干饭跑得飞快，圆润背影自带喜感。",
    "奶仓鼠": "两腮塞满库存表情包，随时准备掏出神图。",
    "奶水豚": "头顶小橘子的情绪稳定天花板，天塌下来先泡澡。",
    "奶海豹": "躺平姿势教科书，啪啪鼓掌是最拿手的捧场技。",
    "奶刺猬": "背上小刺看着扎手，熟了以后其实软乎乎的。",
    "奶鲸鱼": "体积最大心胸最宽，头顶一喷水就是全群鲸喜。",
    "奶猫头鹰": "夜猫子群聊常驻嘉宾，越到深夜越精神。",
    "奶恐龙": "迷你版远古大胃王，小短手护起鸡腿来毫不含糊。",
    "奶鸡腿": "奶龙梦中情腿化身，走到哪都自带防盗警报。",
    "奶布丁": "晃一下抖三抖的甜品系成员，主打一个松弛Q弹。",
    "奶泡芙": "外酥里软的宝藏零食，咬一口全是满格好心情。",
    "奶可颂": "自带烘焙香气的早八救星，弯弯身形很上镜。",
    "奶包子": "白胖褶子整整齐齐，热乎出笼时最受欢迎。",
    "奶吐司": "方方正正的早餐值班员，配一杯温牛奶刚刚好。",
    "奶汉堡": "层层加料的满足感代表，饿的时候看它最管用。",
    "奶荷包蛋": "溏心蛋黄闪闪发亮，早上抽到它一天都元气。",
    "奶西瓜": "夏日吃瓜前排专座，清爽解腻还能顺便看热闹。",
    "奶草莓": "甜度刚好的幸运果子，头顶小绿叶神气得很。",
    "奶仙人掌": "耐旱耐催的佛系盆栽，只要有太阳就能原地开花。",
    "奶云朵": "飘来飘去的发呆搭子，专门收集今天的好天气。",
    "奶幽灵": "一点也不吓人的软萌小鬼，最爱半夜悄悄冒泡。",
    "奶雪人": "围着小围巾的冬日限定，怕热但很爱凑热闹。",
    "奶宇航员": "准备把奶气送到外太空，群聊信号满格发射。",
    "奶星星": "闪闪发光的许愿小挂件，抽到今天自带好运加倍。",
    "奶露营灯": (
        "字节新年礼盒限定隐藏彩蛋！融合 OUTASK TD2 伸缩露营灯的神奇奶蛙，"
        "头顶 93cm 伸缩杆与 720° 柔光灯头，自带折叠三脚架与电量指示肚肚——"
        "官方定价一千五、闲鱼三百块被户外党连夜蹲守的年度摸鱼照明神器。"
    ),
    "奶平安果": (
        "圣诞特别篇限定隐藏彩蛋！套着红彤彤糖霜平安果壳、头戴迷你圣诞帽与金丝蝴蝶结的神奇奶蛙，"
        "咬一口不仅不掉血，还能给全群派发赛博平安奶运与加倍鸡腿祝福。"
    ),
    "奶树懒": "反射弧绕地球半圈的挂树哲人，打字慢但每句都是金句。",
    "奶羊驼": "顶着一头蓬松卷毛的慈祥观察员，随时准备优雅吐出抽象梗。",
    "奶考拉": "每天睡二十小时的补觉宗师，醒着那四小时全用来嚼桉树叶。",
    "奶浣熊": "自带黑眼罩的干脆面大盗，拿到啥都要先去水盆里搓两遍。",
    "奶海獭": "仰泳怀揣小贝壳的贴贴专家，睡觉必须紧紧牵住奶亲的手。",
    "奶火烈鸟": "单脚金鸡独立的粉色时髦精，站着摸鱼也能维持优雅仪态。",
    "奶变色龙": "融入背景板的隐身大师，左眼看群聊右眼盯下班倒计时。",
    "奶河马": "圆润结实的重量级选手，张大嘴不是生气是在等投喂鸡腿。",
    "奶长颈鹿": "脖子长到能越过屏风吃瓜，全群第一个看见新消息的哨兵。",
    "奶袋鼠": "肚皮育儿袋里塞满零食和表情包，随时掏出压箱底神图。",
    "奶水母": "半透明发光的佛系漂浮体，脑子里零烦恼只剩纯粹快乐。",
    "奶河豚": "平时软糯圆滚滚，一被催干活就原地气鼓鼓胀成刺球。",
    "奶蝙蝠": "倒挂在群聊天花板的夜行侠，凌晨三点依然在线发抽象图。",
    "奶独角兽": "头顶彩虹螺旋角的稀世祥瑞，路过哪里哪里的含奶量就翻倍。",
    "奶火锅": "头顶沸腾鸳鸯锅的聚餐统帅，自带毛肚七上八下的节奏感。",
    "奶烧烤": "高举孜然烤串的夜宵局领袖，一句话就能把全群馋到点外卖。",
    "奶饺子": "褶子捏得圆滚滚的喜庆代表，逢年过节必在群里刷屏送福。",
    "奶寿司": "背着厚切三文鱼盖饭团的精致吃货，主打一个鲜掉眉毛。",
    "奶披萨": "头顶拉丝芝士三角帽的碳水快乐弹，谁都无法拒绝再来一块。",
    "奶薯条": "脑袋上插满金黄脆薯条的分享官，路过顺走一根绝不记仇。",
    "奶甜甜圈": "腰间套着粉霜彩针游泳圈的甜度担当，专治一切下午困倦。",
    "奶冰淇淋": "顶着双球甜筒的清凉小可爱，唯一弱点是聊太热会微微化掉。",
    "奶抹茶": "通体微绿的清新苦甜派，表面淡定其实内心全是戏。",
    "奶咖啡": "早八续命冰美式的神圣化身，灌下一口灵魂瞬间归位。",
    "奶泡面": "头顶泡面盖精准计时三分钟，深夜值班与追剧的灵魂伴侣。",
    "奶饭团": "裹着海苔小围裙的朴实干饭王，不花哨但管饱又靠谱。",
    "奶章鱼烧": "头顶木鱼花随风起舞的小圆球，刚出锅记得吹两口防烫嘴。",
    "奶芒果": "热带阳光直晒出的爆汁甜瓜，黄澄澄的配色和奶家族天生绝配。",
    "奶彩虹": "身后自带七彩拱桥的锦鲤本鲤，孵到它今天抽啥都手气爆棚。",
    "奶闪电": "头顶金色锯齿闪电的秒回怪，消息刚发出去它已经回完三行。",
    "奶太阳": "顶着毛绒日光花瓣的小暖炉，专治周一阴雨天和群聊冷场。",
    "奶月亮": "抱着发光月牙枕头的晚安大使，每晚准时催大家早点洗洗睡。",
    "奶机器人": "戴着复古银色头盔的铁皮呆萌娃，一本正经输出最高级冷笑话。",
    "奶外星人": "三只圆眼配弹簧天线的星际访客，跨越光年只为偷师啃鸡腿。",
    "奶魔法师": "戴着星月尖顶帽的奇幻施法者，挥舞魔杖试图把周报变没。",
    "奶海盗": "戴单眼罩举望远镜的掠夺舰长，满世界搜刮群友珍藏表情包。",
    "奶忍者": "绑着深蓝额带的隐匿宗师，精通已读不回与闪现抢红包之术。",
    "奶骑士": "顶着圆桶铁盔举木盾的憨厚卫士，誓死保卫盘里最后一只鸡腿。",
    "奶程序员": "架着黑框眼镜抱紧笔记本的发量守望者，口头禅是代码能跑别动。",
    "奶键盘": "肚皮嵌满清脆机械键帽的输出机器，噼里啪啦打出满屏抽象梗。",
    "奶耳机": "戴着复古大耳罩的沉浸式玩家，只要音量够大就没有听见的催活。",
    "奶盆栽": "稳坐红陶小花盆里头顶冒嫩芽，靠光合作用实现优雅工位摸鱼。",
}


def describe_family_character(character: str) -> str:
    """返回奶家族角色的简短图鉴介绍。"""
    return FAMILY_CHARACTER_PROFILES.get(
        character,
        "奶家族神秘新成员，正在悄悄增加全群含奶量。",
    )


FAMILY_EASTER_EGG_CHARACTERS: frozenset[str] = frozenset({
    "奶露营灯",
    "奶平安果",
})
FAMILY_EASTER_EGG_META: dict[str, dict[str, str]] = {
    "奶露营灯": {
        "edition": "字节新年礼盒限定",
        "skill_hint": "1500流明战术爆闪",
    },
    "奶平安果": {
        "edition": "圣诞特别篇限定",
        "skill_hint": "赛博平安果暴击",
    },
}
FAMILY_EASTER_EGG_TRIGGERS: dict[str, tuple[str, ...]] = {
    "奶露营灯": (
        "奶露营灯",
        "露营灯奶蛙",
        "奶蛙露营灯",
        "字节露营灯",
        "字节新年礼盒",
        "字节新春礼盒",
        "字节礼盒",
        "2026新年礼盒",
        "2027新年礼盒",
        "新年礼盒",
        "新春礼盒",
        "露营灯",
        "outask",
        "td2",
        "闲鱼300",
        "闲鱼三百",
    ),
    "奶平安果": (
        "奶平安果",
        "平安果奶蛙",
        "奶蛙平安果",
        "圣诞彩蛋",
        "圣诞限定奶蛙",
        "圣诞奶蛙",
        "merrychristmas",
        "圣诞快乐",
    ),
}
FAMILY_HIDDEN_CHARACTERS: frozenset[str] = frozenset({
    "西格玛奶蛙", "奶圣诞树", "奶宇航员", "奶鸡腿",
    "奶水豚", "奶粉", "奶星星", "奶恐龙",
    "奶独角兽", "奶火锅", "奶咖啡", "奶彩虹",
    "奶机器人", "奶外星人", "奶程序员",
})
FAMILY_RARE_CHARACTERS: frozenset[str] = frozenset({
    "奶熊猫", "奶鲸鱼", "奶幽灵", "奶布丁",
    "奶泡芙", "奶可颂", "奶汉堡", "奶荷包蛋",
    "奶蘑菇", "奶仙人掌", "奶企鹅", "奶章鱼",
    "奶狐", "奶鹿", "奶柴犬", "奶柯基",
    "奶海獭", "奶火烈鸟", "奶水母", "奶河豚",
    "奶烧烤", "奶寿司", "奶披萨", "奶冰淇淋",
    "奶泡面", "奶章鱼烧", "奶魔法师", "奶海盗",
    "奶忍者", "奶闪电", "奶耳机",
})
FAMILY_SERIES_MAP: dict[str, tuple[str, ...]] = {
    "经典奇遇系": (
        "奶蛙", "奶蛋", "小奶蛙", "奶豆", "奶粉", "奶屎", "豆奶", "奶瓶",
        "西格玛奶蛙", "奶蘑菇", "奶团子", "奶圣诞树", "奶仙人掌", "奶云朵",
        "奶幽灵", "奶雪人", "奶宇航员", "奶星星", "奶西瓜", "奶草莓", "奶露营灯", "奶平安果",
        "奶彩虹", "奶闪电", "奶太阳", "奶月亮", "奶机器人", "奶外星人", "奶魔法师",
        "奶海盗", "奶忍者", "奶骑士", "奶程序员", "奶键盘", "奶耳机", "奶盆栽",
    ),
    "萌兽动物系": (
        "奶鼠", "奶狗", "奶鸡", "奶猫", "奶兔", "奶鱼", "奶熊", "奶猪",
        "奶羊", "奶狐", "奶鹿", "奶象", "奶企鹅", "奶龟", "奶蛇", "奶章鱼",
        "奶蟹", "奶鸟", "奶鸭", "奶鹅", "奶牛", "奶虎", "奶狮", "奶猴",
        "奶熊猫", "奶柴犬", "奶柯基", "奶仓鼠", "奶水豚", "奶海豹", "奶刺猬",
        "奶鲸鱼", "奶猫头鹰", "奶恐龙",
        "奶树懒", "奶羊驼", "奶考拉", "奶浣熊", "奶海獭", "奶火烈鸟", "奶变色龙",
        "奶河马", "奶长颈鹿", "奶袋鼠", "奶水母", "奶河豚", "奶蝙蝠", "奶独角兽",
    ),
    "美食甜品系": (
        "奶茶", "奶糖", "奶酪", "奶鸡腿", "奶布丁", "奶泡芙",
        "奶可颂", "奶包子", "奶吐司", "奶汉堡", "奶荷包蛋",
        "奶火锅", "奶烧烤", "奶饺子", "奶寿司", "奶披萨", "奶薯条", "奶甜甜圈",
        "奶冰淇淋", "奶抹茶", "奶咖啡", "奶泡面", "奶饭团", "奶章鱼烧", "奶芒果",
    ),
}
_CHARACTER_TO_SERIES: dict[str, str] = {
    character: series
    for series, members in FAMILY_SERIES_MAP.items()
    for character in members
}


def family_character_rarity(character: str) -> tuple[str, str]:
    """返回奶家族角色的稀有度代码与展示标签。"""
    if character in FAMILY_EASTER_EGG_CHARACTERS:
        return "easter_egg", "彩蛋限定 ★★★★"
    if character in FAMILY_HIDDEN_CHARACTERS:
        return "hidden", "隐藏限定 ★★★"
    if character in FAMILY_RARE_CHARACTERS:
        return "rare", "稀有 ★★"
    return "common", "普通 ★"


def family_character_series(character: str) -> str:
    """返回奶家族角色所属图鉴系列。"""
    return _CHARACTER_TO_SERIES.get(character, "经典奇遇系")


def match_family_easter_egg_trigger(text: str) -> str | None:
    """匹配指向奶家族隐藏彩蛋角色的口令/关键词（需在 @机器人 或私聊场景触发）。"""
    cleaned = re.sub(r"[\s！!。？?~～，,：:]+", "", text.strip()).lower()
    if not cleaned:
        return None
    for character, keywords in FAMILY_EASTER_EGG_TRIGGERS.items():
        if any(keyword in cleaned for keyword in keywords):
            return character
    return None


def match_family_character_guess(text: str, *, allow_short: bool = False) -> str | None:
    """匹配群友对奶家族剪影猜猜看的作答（支持「奶水豚」「水豚」「幽灵奶」「这是奶水豚吗」等）。"""
    cleaned = re.sub(
        r"^(?:这不就是|难道是|这是|猜一下|我猜是?|答案是?|猜|是|答)[\s：:]*",
        "",
        text.strip(),
    )
    cleaned = re.sub(r"[吗呢啊呀吧啦！!。？?~～\s]+$", "", cleaned)
    if not cleaned:
        return None
    if cleaned in FAMILY_CHARACTER_PROFILES:
        return cleaned
    lowered = cleaned.lower()
    if lowered in {"露营灯", "露营灯奶", "字节露营灯", "露营灯奶蛙", "奶蛙露营灯", "td2", "outask"}:
        return "奶露营灯"
    if lowered in {"平安果", "赛博平安果", "苹果奶", "苹果奶蛙", "平安果奶蛙", "奶蛙平安果"}:
        return "奶平安果"
    # 兼容反着叫「幽灵奶」「水豚奶」「龙奶」等口语叫法。
    if cleaned.endswith("奶") and len(cleaned) >= 2:
        reversed_name = f"奶{cleaned[:-1]}"
        if reversed_name in FAMILY_CHARACTER_PROFILES:
            return reversed_name
    # 兼容少写前缀「奶」的口语猜法，例如答「水豚」匹配「奶水豚」；卡片输入框允许单字如「蛙」。
    min_len = 1 if allow_short else 2
    prefixed = f"奶{cleaned}"
    if len(cleaned) >= min_len and prefixed in FAMILY_CHARACTER_PROFILES:
        return prefixed
    return None


REPEAT_PERCENT = 3
REPEAT_COOLDOWN_SECONDS = 120
COLD_PERCENT = 3
REPEAT_PHRASES = (
    "奶龙也这么觉得，鸡腿拿来！",
    "奶蛙听完笑得肚子疼",
    "我是奶龙，我再说一遍！",
    "奶蛙：呱，你小子说到我心坎里了",
    "奶龙举双手赞成，顺便申请加餐",
    "这句话含奶量超标，本龙亲自复读认证",
    "附议！奶龙连夜给这句话盖了三个章",
    "讲得太好了，奶龙决定原话抄进饭前演讲稿",
    "奶龙点头点得天线都快甩飞了",
    "没错没错，这句必须贴在食堂公告栏",
    "奶龙刚嚼完鸡腿，特地停下来给你鼓个掌",
    "奶蛙在荷叶上连拍三下大腿表示同意",
    "这句说得太通透了，西格玛奶蛙都点了赞",
    "奶龙已把这句话设为今日循环播报",
    "太有道理了，奶龙大肚肚听完都 duang 了一下",
    "群里难得出现一句实话，本龙替你广播一遍",
    "奶龙抄笔记中，顺手往旁边画了根鸡腿",
    "奶蛙：呱，这句话值得进本周群聊精选",
    "奶龙宣布：这句复读不收版权费",
    "好家伙，你把我下一秒要说的话提前剧透了",
    "本龙强烈支持，今天谁反对谁请吃鸡腿",
    "奶蛙刚从池塘冒头就听见这句，当场笑出声",
    "奶龙认证为今日最有含金量的发言",
    "小七听了都说这句总结得比PPT还清楚",
)
COLD_REPLIES = (
    "奶龙忙着啃鸡腿，等会儿再说",
    "奶蛙：嗯嗯，呱",
    "知道了知道了，奶龙先躺一会儿",
    "奶蛙看了一眼，又缩回荷叶底下了",
    "已读不回，奶龙先吃口鸡腿",
    "奶蛙：哦",
    "奶龙假装没看见",
    "收到，但奶龙决定先摆一会儿",
    "奶龙电量只剩 3%，现在只对开饭有反应",
    "消息已送达，但奶龙的脑子正在午休",
    "奶蛙轻轻呱了一声，意思是你先忙",
    "奶龙听见了，但鸡腿此刻更需要我",
    "已阅，奶龙把这条消息先折成纸飞机了",
    "奶龙正在原地省电，有大事请用鸡腿唤醒",
    "奶蛙斜了一眼屏幕，决定继续晒太阳",
    "嗯嗯很棒，奶龙决定先去翻个身",
    "你的消息很急，但奶龙此刻很慢",
    "奶龙假装信号不好，滋滋滋听不清",
    "奶蛙把荷叶拉高了一点，暂时谢绝营业",
    "收到啦，等奶龙吃完这顿鸡腿再研究",
    "奶龙点了个敷衍的赞，然后溜去厨房了",
    "这条消息先排队，前面还有两根鸡腿没啃完",
    "奶蛙：行吧，你开心就好，呱",
    "奶龙现在处于低功耗发呆模式，请稍候",
    "已读，但本龙今日配额只够回这三个字",
    "奶龙打了个哈欠，把回复推迟到下辈子",
    "奶蛙翻完白眼已经游回塘底了",
    "听着挺像正经事，那奶龙更要装睡了",
    *FLUX_CASUAL_ROAST_LINES,
)
SAFE_COLD_REPLIES = tuple(
    line for line in COLD_REPLIES
    if "flux" not in line.lower() and "meego" not in line.lower()
)

_PAIR_THEMES: tuple[tuple[str, ...], ...] = (
    ("奶龙", "龙", "恐龙", "鸡腿", "小七", "暴暴龙", "饭碗", "大胃", "肚皮", "天线"),
    ("奶蛙", "奶娃", "蛙", "荷叶", "呱", "扣篮", "通透", "捧腹", "斜眼", "西格玛"),
    (
        "猫", "狗", "柴犬", "柯基", "兔", "熊", "熊猫", "猪", "羊", "狐", "鹿", "象",
        "鼠", "仓鼠", "刺猬", "水豚", "龟", "蛇", "鱼", "鲸", "海豹", "鸟", "猫头鹰",
        "鸡", "鸭", "鹅", "牛", "蟹", "企鹅", "章鱼", "虎", "狮", "猴", "狼",
    ),
    (
        "茶", "糖", "酪", "豆", "蛋", "荷包蛋", "粉", "饼", "糕", "包", "包子", "团",
        "布丁", "泡芙", "可颂", "吐司", "汉堡", "西瓜", "草莓", "酸", "甜", "椰",
        "冰", "热", "鲜", "纯", "炼", "厚", "瓶", "碗",
    ),
    ("圣诞树", "蘑菇", "仙人掌", "云朵", "幽灵", "雪人", "宇航员", "星星"),
    ("嘎", "呱", "汪", "喵", "咕", "叽", "嘻", "嘿", "哈", "嘤", "哼", "吨"),
    ("抽象", "零帧", "起手", "硬控", "红温", "破防", "发癫", "复读", "入典", "逆天", "魔性", "鬼畜", "摆烂", "躺平", "摸鱼", "打工"),
)
_CLEAN_RE = re.compile(r"[\s·•\.\-_—~～!！?？,，。:：;；/\\()（）\[\]【】<>《》'\"]+")
_CandidateT = TypeVar("_CandidateT")


def _clean_name(value: str | None) -> str:
    if not value:
        return ""
    return _CLEAN_RE.sub("", value.strip().casefold())


def _milk_core(value: str | None) -> str:
    cleaned = _clean_name(value)
    return cleaned.replace("奶", "") or cleaned


def _char_jaccard(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    a, b = set(left), set(right)
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _text_affinity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    jaccard = _char_jaccard(left, right)
    seq = SequenceMatcher(None, left, right, autojunk=False).ratio()
    contains = 0.25 if (len(left) >= 2 and left in right) or (len(right) >= 2 and right in left) else 0.0
    return min(1.0, 0.5 * jaccard + 0.5 * seq + contains)


def _theme_affinity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    left_themes = {
        idx for idx, keywords in enumerate(_PAIR_THEMES)
        if any(keyword in left for keyword in keywords)
    }
    right_themes = {
        idx for idx, keywords in enumerate(_PAIR_THEMES)
        if any(keyword in right for keyword in keywords)
    }
    if not left_themes or not right_themes:
        return 0.0
    return len(left_themes & right_themes) / len(left_themes | right_themes)


def milk_pair_relevance(
    user_display_name: str | None,
    user_milk_name: str | None,
    partner_display_name: str | None,
    partner_milk_name: str | None,
) -> float:
    """根据原名与奶名的字面、交叉和主题相关度计算 [0, 1] 配对分。"""
    u_name = _clean_name(user_display_name)
    p_name = _clean_name(partner_display_name)
    u_milk = _clean_name(user_milk_name)
    p_milk = _clean_name(partner_milk_name)
    u_core = _milk_core(user_milk_name)
    p_core = _milk_core(partner_milk_name)

    name_score = _text_affinity(u_name, p_name)
    if u_name and p_name and u_name[0] == p_name[0]:
        # 同姓或同首字加权。
        name_score = min(1.0, name_score + 0.2)

    milk_score = _text_affinity(u_core, p_core)
    theme_score = _theme_affinity(u_milk or u_name, p_milk or p_name)
    if theme_score > 0:
        milk_score = min(1.0, max(milk_score, 0.45 * theme_score + 0.55 * milk_score))
    if (
        len(u_milk) == len(p_milk) == 2
        and u_milk.startswith("奶")
        and p_milk.startswith("奶")
    ):
        milk_score = min(1.0, milk_score + 0.12)

    cross_score = max(
        _text_affinity(u_name, p_core),
        _text_affinity(p_name, u_core),
    )

    if u_milk and p_milk:
        total = 0.45 * milk_score + 0.35 * name_score + 0.20 * cross_score
    else:
        total = 0.60 * name_score + 0.40 * max(cross_score, theme_score * 0.5)
    return max(0.0, min(1.0, total))


def choose_relevant_milk_partner(
    user_display_name: str | None,
    user_milk_name: str | None,
    candidates: Sequence[tuple[_CandidateT, str | None, str | None]],
) -> tuple[_CandidateT, int]:
    """按名字和奶名相关度优先挑选搭子，并返回与相关度挂钩的今日默契度。"""
    if not candidates:
        raise ValueError("candidates must not be empty")
    scored = [
        (
            milk_pair_relevance(user_display_name, user_milk_name, display_name, milk_name),
            item,
        )
        for item, display_name, milk_name in candidates
    ]
    scored.sort(key=lambda entry: entry[0], reverse=True)
    top_score = scored[0][0]
    if top_score <= 0.0:
        chosen_score, chosen = secrets.choice(scored)
    else:
        # 仅在相关度靠前的候选中按平方权重抽样，既优先高相关又保留换搭子多样性。
        pool = scored[: min(len(scored), 5)]
        weights = [max(1, int(round((score * 100) ** 2))) for score, _ in pool]
        pick = secrets.randbelow(sum(weights))
        cumulative = 0
        chosen_score, chosen = pool[0]
        for (score, item), weight in zip(pool, weights, strict=True):
            cumulative += weight
            if pick < cumulative:
                chosen_score, chosen = score, item
                break
    # 默契度与名字/奶名相关度正相关，并保留小幅每日浮动。
    base = 52 + round(chosen_score * 46)
    jitter = secrets.randbelow(11) - 3
    compatibility = max(1, min(100, base + jitter))
    return chosen, compatibility


VOICE_COLD_TEMPLATES = (
    "{target}，奶龙看了一眼，决定先吃口鸡腿再理你。",
    "{target}，嗯嗯，呱，奶蛙已经缩回荷叶底下了。",
    "{target}，知道了知道了，你先自己冷静一会儿吧。",
    "{target}，已读，但奶龙今天电量不足，懒得回。",
    "{target}，哦，就这啊，奶蛙都懒得翻白眼。",
    "{target}，收到，你的消息已被奶龙移入鸡腿回收站。",
    "{target}，先排个队，奶龙前面还有三根鸡腿要忙。",
    "{target}，嗯嗯说得挺好，奶龙决定假装信号断了。",
    "{target}，奶蛙刚斜了你一眼，连荷叶都往旁边挪了两寸。",
    "{target}，已阅，奶龙把这条先存进明天再说文件夹。",
    "{target}，别急别急，奶龙的脑子还在饭桌上没赶回来。",
    "{target}，哇塞好厉害，那奶龙先去睡个回笼觉了。",
    "{target}，你先说着，奶龙先把耳朵调成省电模式。",
    "{target}，收到通知，但本龙今日营业额度已用完。",
)
VOICE_COLD_SOLO = (
    "奶龙忙着啃鸡腿，等会儿再说。",
    "奶蛙：嗯嗯，呱。",
    "知道了知道了，奶龙先躺一会儿。",
    "已读不回，奶龙先吃口鸡腿。",
    "奶蛙看了一眼，又缩回荷叶底下了。",
    "收到，但奶龙决定先摆一会儿。",
    "奶龙正在省电发呆，有事请拿鸡腿投喂。",
    "奶蛙轻轻呱了一声，意思是你先忙你的。",
    "嗯嗯好棒，本龙先翻个身继续躺平。",
    "奶龙假装没看见，并且往嘴里塞了口零食。",
    "奶蛙翻完白眼已经游回池塘深处了。",
    "今日回复库存已售罄，请明天带鸡腿再来。",
)
VOICE_PRAISE_TEMPLATES = (
    "{target}也太强了吧，今天的鸡腿必须分你最大那根！",
    "{target}一出手，连西格玛奶蛙都要给你鼓掌呱！",
    "哇塞，{target}简直是全群含奶量最高的崽，太顶了！",
    "{target}今天闪闪发光，奶龙宣布你就是今日最佳奶家人！",
    "夸爆{target}！脑子灵光长得又好看，荷叶C位必须留给你！",
    "{target}太靠谱了，奶龙愿把珍藏的鸡腿全数奉上！",
    "全体奶家族起立！给{target}颁一个含奶量满分金牌！",
    "{target}简直自带高光，连小七看了都要给你点十个赞！",
    "有{target}在群里，今天的气氛直接拉到天花板！",
    "{target}不仅眼光好还特别靠谱，奶龙大肚肚都要为你鼓掌！",
    "连平时最傲娇的暴暴龙见了{target}，都得服气说一句真行！",
    "{target}今天运气和实力双双在线，绝对是群聊锦鲤本鲤！",
    "必须给{target}点个大大的赞，奶蛙在荷叶上都跳起舞来呱！",
    "论全群谁最讨喜，奶龙和奶蛙一致投票给{target}！",
)
VOICE_CALLOUT_TEMPLATES = (
    "{target}！{target}！别摸鱼了，赶紧{reason}，奶龙等得鸡腿都凉了！",
    "呼叫{target}！全体奶家人都在等你{reason}，速来报到呱！",
    "{target}快出来！再不{reason}，奶蛙就要顺着网线去敲你门了！",
    "紧急播报：{target}请立刻放下手里的鸡腿，火速去{reason}！",
    "全群寻人启事：{target}请火速现身{reason}，别假装离线啦！",
    "叮咚！{target}你的奶龙催办专员上线了，赶紧{reason}！",
    "{target}听见没？荷叶都晃三圈了，快出来{reason}呱！",
    "奶龙敲碗提醒：{target}再不去{reason}，鸡腿就不给你留啦！",
    "雷达锁定{target}！别潜水啦，大家就等你{reason}呢！",
    "最高级别奶家召集令：{target}请立刻闪现到场{reason}！",
)
VOICE_CALLOUT_NO_REASON_TEMPLATES = (
    "{target}！{target}！快出来冒泡，奶龙喊你呢！",
    "呼叫{target}！别潜水了，快出来跟奶家人报道呱！",
    "{target}在不在？奶蛙已经在荷叶上等你半天了！",
    "全体起立，请{target}立刻闪亮登场！",
    "全群寻人：{target}快冒个泡，不然奶龙要把你鸡腿吃掉了！",
    "叮咚叮咚，{target}请接收来自奶家族的紧急传呼！",
    "{target}快现身吧，池塘边已经给你留好前排荷叶了呱！",
    "奶龙举着大喇叭喊话：{target}快出来玩，别躲着摸鱼啦！",
    "检测到{target}长时间未冒泡，奶龙特派员前来敲门！",
    "快出来快出来，{target}不在，群里含奶量都降了一半！",
)

_DUB_FALLBACK_LINES: dict[str, tuple[str, ...]] = {
    "nailong": (
        "我是奶龙，这张图必须配一根大鸡腿！",
        "看我这表情，是不是已经把你硬控住了！",
        "别拍了别拍了，奶龙的饭碗都要藏不住了！",
        "哼，今天也是含奶量爆表的一天！",
        "我的大肚肚真的很酷酷，这波必须点赞！",
        "干啥啥不行，干饭第一名，开饭啦！",
        "小七快看，本龙今天是不是又帅出新高度了！",
        "别问我在干嘛，问就是在盘算下顿吃什么！",
        "我是奶龙！我才是奶龙！这气场谁顶得住！",
        "再看一眼，我就把你的鸡腿也顺手收编了！",
    ),
    "naiwa": (
        "呱，就这？奶蛙已经看透一切了。",
        "笑得我荷叶都在抖，太抽象了呱！",
        "西格玛奶蛙从不回头看爆炸，呱。",
        "别催了，奶蛙正准备缩回池塘摆烂呢。",
        "哦齁齁齁哈哈哈哈，这画面我能笑到下班！",
        "奶蛙斜眼一扫，瞬间看穿了你的小心思呱！",
        "刚扣完篮落地，就让我看这个，挺有意思呱。",
        "荷叶留给你，热闹我来看，呱！",
        "这波操作太逆天，连荷塘的水都笑出波纹了！",
        "别问，问就是奶蛙已读并回了一个大白眼呱。",
    ),
    "other": (
        "这张图有点东西，奶龙先收藏为敬！",
        "好家伙，连奶蛙看了都要愣三秒呱。",
        "这画面信息量太大，奶龙脑子要烧干了！",
        "虽然查无此奶，但笑点已经超标啦！",
        "奶龙鉴定完毕：这图值得进今日群聊名场面！",
        "嗯？这画风不对劲，但本龙很喜欢！",
        "奶蛙看完直接扣了个问号，顺便点了个赞呱！",
        "快存下来，以后斗图肯定能派上大用场！",
    ),
}
_DUB_PREFIX_RE = re.compile(
    r"^(?:这是一张|图中是|图里是|画面中是|画面中|图中|图里|图片里|图片中|表情包里|这张图是|这张表情包是)[，,：:\s]*"
)
_DUB_MOOD_OPENERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("笑", "大笑", "捧腹", "乐", "开心", "高兴", "得意"), "哈哈哈"),
    (("无语", "翻白眼", "冷漠", "鄙视", "嫌弃", "斜眼", "白眼"), "就这？"),
    (("哭", "委屈", "流泪", "伤心", "难过", "破防"), "呜呜呜"),
    (("怒", "生气", "红温", "暴躁", "炸毛", "凶"), "气死我了！"),
    (("吃", "鸡腿", "干饭", "零食", "饿", "馋"), "香迷糊了，"),
    (("睡", "躺", "困", "摆烂", "摸鱼", "懒"), "先躺会儿，"),
    (("惊", "震惊", "呆", "愣", "懵", "吓"), "好家伙！"),
)


def build_voice_cold_line(target: str | None = None) -> str:
    """生成语音冷暴力/阴阳台词。"""
    cleaned = (target or "").strip()
    if not cleaned:
        return secrets.choice(VOICE_COLD_SOLO)
    return secrets.choice(VOICE_COLD_TEMPLATES).format(target=cleaned)


def build_voice_praise_line(target: str | None = None) -> str:
    """生成语音夸夸台词。"""
    cleaned = (target or "").strip() or "你"
    return secrets.choice(VOICE_PRAISE_TEMPLATES).format(target=cleaned)


def build_voice_callout_line(target: str, reason: str | None = None) -> str:
    """生成语音喊人/催人台词。"""
    cleaned_target = target.strip() or "群友"
    cleaned_reason = (reason or "").strip(" ，,。.!！?？：:")
    if cleaned_reason:
        return secrets.choice(VOICE_CALLOUT_TEMPLATES).format(
            target=cleaned_target,
            reason=cleaned_reason,
        )
    return secrets.choice(VOICE_CALLOUT_NO_REASON_TEMPLATES).format(
        target=cleaned_target,
    )


def build_sticker_dub_line(
    *,
    label: str | None,
    description: str | None,
    voice: str,
) -> str:
    """根据图片分类与表情描述生成简短有梗的配音台词。"""
    raw = (description or "").strip()
    if raw:
        first_clause = re.split(r"[。！？!\?\n；;]+", raw)[0].strip(" ，,：:")
        first_clause = _DUB_PREFIX_RE.sub("", first_clause).strip(" ，,：:")
        if len(first_clause) > 22:
            first_clause = first_clause[:22].rstrip("，,、 ")
        if first_clause:
            opener = ""
            for keywords, candidate in _DUB_MOOD_OPENERS:
                if any(word in raw for word in keywords):
                    opener = candidate
                    break
            tail = "呱！" if voice == "naiwa" else "！"
            if first_clause.endswith(("！", "!", "？", "?", "呱")):
                tail = ""
            return f"{opener}{first_clause}{tail}"
    bucket = label if label in _DUB_FALLBACK_LINES else (
        "naiwa" if voice == "naiwa" else "nailong"
    )
    return secrets.choice(_DUB_FALLBACK_LINES[bucket])


def milk_relationship_tier(
    *,
    total_pairs: int,
    mutual_days: int,
    avg_compatibility: float,
    relevance_score: float,
) -> str:
    """根据历史配对次数、双向奔赴天数和名字相关度评定关系等级。"""
    if mutual_days >= 2 or (total_pairs >= 5 and avg_compatibility >= 80):
        return "天选灵魂奶CP"
    if mutual_days >= 1 or total_pairs >= 3:
        return "双向奔赴奶搭子"
    if total_pairs >= 1:
        return "有缘奶搭子"
    if relevance_score >= 0.45:
        return "命中注定（待配对解锁）"
    return "初见奶缘（还没配到过）"
