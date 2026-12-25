from __future__ import annotations

import argparse
import os
import re
import secrets
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime, time
from difflib import SequenceMatcher
from typing import Any, Literal

from ..classification.milk import combined_milk_concentration
from ..classification.model import Prediction
from ..domain.meme_remix import meme_milk_name
from ..domain.milk_fortune import FORTUNE_FACES, FORTUNE_SETS, FortuneCollection, MilkFortune
from ..domain.milk_name_long_words import (
    MILK_NAME_CHARACTERS,
    MILK_NAME_FOREIGN,
    MILK_NAME_PREFIXES,
    MILK_NAME_TITLES,
)
from ..domain.milk_name_words import (
    MILK_NAME_ANIMALS,
    MILK_NAME_LONG_PERCENT,
    MILK_NAME_MAX_LENGTH,
    MILK_NAME_SUFFIXES,
    MILK_NAME_VARIANTS,
)
from ..domain.rarity import Rarity
from ..integrations.speech import MAX_SPEECH_CHARS
from ..persistence.storage import (
    CatalogStats,
    DailyStats,
    GuessRanking,
    GuessResult,
    GuessRound,
    HunterRanking,
    MilkFamilyMember,
    ObservationRecord,
)
from .help_render import HELP_SECTION_ALIASES

DISPLAY_LABELS = {
    "nailong": "奶龙",
    "naiwa": "奶蛙",
    "other": "其他",
}
# “其他”图按现有奶含量分档接梗；偏奶时怀疑漏识别，文字和卡片共用文案。
OTHER_MILKY_THRESHOLD = 40
OTHER_MILKY_REACTIONS = (
    "这不是奶娃吧？！",
    "别吓我，这不会真是奶龙吧？！",
    "坏了，该不会是奶娃混进来了吧？！",
    "等会儿，我怎么越看越像奶龙？！",
    "救命，这奶味不对劲啊？！",
    "嘶……你最好真不是奶龙！",
    "完了，不会又让奶娃蒙混过关了吧？！",
    "别吧？！奶龙已经藏成这样了？！",
    "我有点慌，这张真不是奶娃？！",
    "不敢细看了，怎么有股奶龙味？！",
    "你别过来啊！该不会是奶娃吧？！",
    "先别笑，我怕这真是没认出来的奶龙！",
    "这是奶龙吗？！",
    "奶蛋救我",
    "你们奶家人",
    "等等，我天线怎么突然警报大响？！这不会是伪装奶龙吧！",
    "咪着眼睛看三秒，怎么越瞄越像奶蛙穿了马甲？！",
    "糟糕，雷达显示含奶量超标，你老实交代这是不是奶龙！",
    "嘶，空气里飘来一股熟悉的大肚肚气息，快说你是不是奶家人！",
    "我合理怀疑这是奶龙换了个滤镜混进群里的！",
    "这黄乎乎的配色，怎么看都像是奶家族失散多年的远房亲戚！",
    "快呼叫小七来验明正身，我总觉得它下一秒就要喊开饭了！",
    "别动！你再转个身让我看看，背影怎么这么像奶蛙？！",
    "警报拉响！疑似高浓度奶系生物潜伏在本图之中！",
    "我先不乱判，但我的直觉告诉我这图跟奶龙脱不了干系！",
    "好浓的可疑奶气，差一点就要给它发奶家族户口本了！",
)
OTHER_REACTIONS = (
    "等等，奶龙呢？奶蛙呢？！",
    "好家伙，奶龙奶蛙都没来？！",
    "不是，怎么还混进来一张别的？！",
    "嚯？！这位走错片场了吧！",
    "嗯？！说好的奶龙奶蛙呢？",
    "我奶呢？！那么大一口奶呢？！",
    "啊这？！查无此奶！",
    "等会儿？！奶龙奶蛙一个都没对上！",
    "你管这叫奶图？！我得再看一眼！",
    "救命？！奶龙奶蛙集体缺席！",
    "天线扫了三圈，报告：本图含奶量约等于纯矿泉水！",
    "奶龙探头看了一眼，确认不是自家人又缩回饭碗后面了！",
    "奶蛙蹲在荷叶上揉了揉眼：这位嘉宾不在池塘名单里呱！",
    "好清新的画风，可惜奶龙和奶蛙今天都没买这张票！",
    "翻遍六十五位奶家族花名册，也没找到这位新面孔！",
    "鉴定完毕：此图零添加零奶气，请放心食用！",
    "嗯？奶龙鸡腿雷达毫无波动，看来是友军路过！",
    "不是奶龙也不是奶蛙，但成功吸引了本龙两秒注意力！",
    "群聊巡检报告：未发现任何奶龙或奶蛙出没痕迹！",
    "奶龙戴上放大镜看了半天，宣布这是一张纯正的局外图！",
)
CORRECTION_PATTERN = re.compile(r"^(?:纠正(?:为|成)?|改成|这是)\s*(奶龙|奶蛙|其他)$")
COMMAND_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
# 猜图抢答：在奶龙/奶蛙/其他三类之间抢答。
GUESS_ANSWER_LABELS = {
    "奶龙": "nailong",
    "奶蛙": "naiwa",
    "其他": "other",
}
GUESS_ANSWER_PATTERN = re.compile(r"^(?:猜|是|答案是?)?\s*(奶龙|奶蛙|其他)$")
DEFAULT_ANNUAL_BROADCAST_MONTH = 12
DEFAULT_ANNUAL_BROADCAST_DAY = 30
DEFAULT_ANNUAL_BROADCAST_TIME = time(10, 30)
DOUYIN_TOPIC_PATTERN = re.compile(r"(?<!\S)#([^\s#，。！？、,.!?]{1,30})")

COMMAND_INTENTS = (
    (
        "奶家族盲盒",
        "随机抽一位奶家族角色并记录是否首次解锁",
        "游戏",
        ("奶家族", "家族盲盒"),
    ),
    (
        "奶家族图鉴",
        "查看个人 108 位奶家族图鉴收集墙与进度",
        "游戏",
        ("我的奶家族", "盲盒图鉴", "图鉴榜", "送盲盒"),
    ),
    (
        "结奶亲 @群友",
        "1v1 双向结奶亲，每满 24h 机器人私聊送奶蛋孵化新成员",
        "奶名",
        ("求奶亲", "断奶亲", "孵奶蛋", "看奶蛋"),
    ),
    (
        "猜剪影",
        "开启一局奶家族剪影猜猜看，答对解锁图鉴",
        "游戏",
        ("剪影猜猜看", "剪影猜角色", "剪影榜", "公布剪影答案"),
    ),
    (
        "大乱斗 @群友",
        "派出奶家族角色进行 3 回合抢鸡腿大乱斗",
        "游戏",
        ("奶家族大乱斗", "决斗", "抢鸡腿", "鸡腿榜"),
    ),
    (
        "入典",
        "回复消息将群友神发言做成「奶家典中典」名场面海报",
        "创作",
        ("记小本本", "群聊黑历史", "随机入典", "入典榜"),
    ),
    ("奶家人配对", "抽取今天的群友搭子", "奶名", ("配对", "今日搭子", "奶家人 配对")),
    ("配对换一个", "每天可换一次群友搭子", "奶名", ("换搭子",)),
    ("奶CP榜", "查看本群奶家人关系网与CP排行", "奶名", ("奶家人关系网", "关系网", "CP榜")),
    ("我的奶族谱", "查看自己的历史奶搭子记录", "奶名", ("奶族谱", "配对记录")),
    ("我和 @群友 缘分", "查看和指定群友的奶缘分", "奶名", ("查缘分", "奶缘分")),
    ("取奶名 奶狗", "自选奶名", "奶名", ("取名", "改名", "自定义奶名", "换个名字")),
    ("求赐名", "随机换一个奶名", "奶名", ("赐名", "随机名字", "随机奶名", "重新取名")),
    ("今日奶运", "抽今天的奶签", "奶签", ("抽签", "今日运势", "今天运气", "奶运")),
    ("语录", "随机抽取一条语录", "奶签", ("随机语录", "来句语录", "抽象语录")),
    (
        "黑flux",
        "随机吐槽一句 Flux（可加主题：身份/误报/重复/范围）",
        "奶签",
        ("吐槽flux", "骂flux", "flux笑话"),
    ),
    ("奶签收藏册", "查看奶签收藏", "奶签", ("看奶签", "收藏奶签", "签册", "奶签图鉴")),
    ("奶签历史", "查看历史奶签", "奶签", ("历史签", "以前的奶签", "奶签记录")),
    ("随机奶图", "随机领取一张奶图", "识图", ("随机图片", "来张图", "发奶图", "给张奶龙")),
    ("奶龙图鉴", "查看最近收录的奶图", "识图", ("图库", "看图鉴", "奶图列表")),
    ("标怪图", "把回复的图片加入怪图池", "识图", ("怪图", "加入怪图", "收藏怪图")),
    ("纠正为奶龙", "修正回复图片的分类", "识图", ("识别错了", "改分类", "纠正识别")),
    ("找图 一只很无语的奶蛙", "用一句话搜索表情", "表情", ("找表情", "表情搜索", "搜图")),
    ("表情信息", "查看回复图片的描述", "表情", ("图片描述", "表情描述", "标注信息")),
    ("标注表情 描述", "修改回复图片的描述", "表情", ("改描述", "人工标注", "描述表情")),
    ("表情标注台", "打开 Web 图库和多维表格", "表情", ("表情后台", "标注后台")),
    ("查梗 关键词", "查询梗百科", "表情", ("查梗", "梗百科", "什么梗")),
    ("热梗", "查看本地缓存的热门梗", "表情", ("最近的梗", "热门梗", "梗排行")),
    ("猜图", "开始一局盲盒猜图", "游戏", ("猜图片", "猜一猜", "开一局", "盲盒")),
    ("公布答案", "揭晓当前猜图答案", "游戏", ("答案", "揭晓", "看答案")),
    ("猜图榜", "查看猜图积分排行", "游戏", ("积分榜", "猜图排行", "排行榜")),
    (
        "奶峰生成器 文字",
        "制作奶系文字图或奶图梗图",
        "创作",
        ("文字图", "做表情包", "奶字", "生成图片"),
    ),
    (
        "随机梗图",
        "用真实奶图配搞笑短文案生成表情包梗图",
        "创作",
        ("来张梗图", "奶龙梗图", "奶蛙梗图", "配梗", "配字"),
    ),
    ("奶龙化 @群友", "把群友头像套入奶龙模板", "创作", ("奶蛙化", "头像奶龙化", "头像奶蛙化")),
    (
        "像素奶图",
        "把奶图转换成彩色像素消息卡片",
        "创作",
        ("像素化", "像素图", "字符奶图", "字符画"),
    ),
    (
        "高斯泼溅",
        "把表情包转换成伪 3D 高斯泼溅动图",
        "创作",
        ("高斯点云", "伪3d", "3d化", "高斯3d"),
    ),
    (
        "奶蛙大赛",
        "查看第一届奶蛙创作大赛规则、赛道与展播",
        "创作",
        (
            "活动", "创作大赛", "投稿通道", "推广活动",
            "创作灵感", "登记作品", "展示作品", "冠名播放",
        ),
    ),
    ("奶龙说 你好", "用奶龙声音读出台词", "语音", ("奶龙语音", "读一下", "说句话")),
    ("奶蛙说 你好", "用奶蛙声音读出台词", "语音", ("奶蛙语音", "奶蛙说话")),
    ("奶娘说 你好", "用奶娘声音读出台词", "语音", ("奶娘语音", "奶娘说话")),
    ("语音冷暴力 @群友", "用奶龙/奶蛙语音阴阳冷暴力", "语音", ("冷暴力", "阴阳", "奶龙骂他")),
    ("语音夸夸 @群友", "用奶龙/奶蛙语音彩虹屁夸夸", "语音", ("夸夸", "夸我", "奶龙夸夸")),
    ("语音喊人 @群友 写代码", "用奶龙/奶蛙语音催人冒泡", "语音", ("喊人", "帮我催", "催一下")),
    ("奶图配音", "回复图片用对应角色音色看图配音", "语音", ("给这张图配音", "配音", "看图配音")),
    ("今日含奶量", "查看本群今日统计", "设置", ("统计", "日报", "群数据", "含奶量")),
    ("安静一点", "关闭主动推送", "设置", ("闭嘴", "少说话", "别主动发")),
    ("开始说话", "恢复主动推送", "设置", ("恢复说话", "活跃一点", "继续推送")),
    ("初始化", "登记群成员并扫描历史表情", "设置", ("初始化群聊", "扫描群聊", "登记成员")),
)

# 高频口语短句直接映射为标准指令，只在被 @ 或私聊且精确匹配短句时生效，避免抢走正常聊天。
COLLOQUIAL_COMMAND_ALIASES: dict[str, str] = {
    "抽签": "今日奶运",
    "抽个签": "今日奶运",
    "抽奶签": "今日奶运",
    "算命": "今日奶运",
    "今日运势": "今日奶运",
    "看看运势": "今日奶运",
    "测运势": "今日奶运",
    "开盲盒": "奶家族盲盒",
    "抽盲盒": "奶家族盲盒",
    "开个盲盒": "奶家族盲盒",
    "抽个盲盒": "奶家族盲盒",
    "看奶家族": "奶家族图鉴",
    "收集册": "奶家族图鉴",
    "剪影": "猜剪影",
    "玩剪影": "猜剪影",
    "奶家族决斗": "大乱斗",
    "来场乱斗": "大乱斗",
    "记本本": "入典",
    "看黑历史": "随机入典",
    "看名场面": "随机入典",
    "配对": "奶家人配对",
    "找搭子": "奶家人配对",
    "今日搭子": "奶家人配对",
    "抽搭子": "奶家人配对",
    "捞瓶子": "找漂流瓶",
    "捡瓶子": "找漂流瓶",
    "捡漂流瓶": "找漂流瓶",
    "捞个瓶子": "找漂流瓶",
    "来张图": "随机奶图",
    "来张奶龙": "随机奶图",
    "来张奶蛙": "随机奶图",
    "发张奶图": "随机奶图",
    "发奶图": "随机奶图",
    "看图鉴": "奶龙图鉴",
    "图库": "奶龙图鉴",
    "奶图列表": "奶龙图鉴",
    "换名字": "求赐名",
    "换个名": "求赐名",
    "赐名": "求赐名",
    "随机取名": "求赐名",
    "看年报": "年度报告",
    "年报": "年度报告",
    "年度总结": "年度报告",
    "我的年报": "年度报告",
    "群年报": "群年度报告",
    "群年度总结": "群年度报告",
    "随机语录": "语录",
    "来句语录": "语录",
    "热门梗": "热梗",
    "最近的梗": "热梗",
    "来张表情包": "随机梗图",
    "做个表情包": "随机梗图",
    "来个梗图": "随机梗图",
    "表情包梗图": "随机梗图",
}
ZERO_ARG_MILK_TEXT_SAMPLES = (
    "鸡腿拿来！",
    "我是奶龙！",
    "今天摸鱼",
    "笑得肚子疼",
    "干饭第一名",
)
ZERO_ARG_SPEECH_SAMPLES: dict[str, tuple[str, ...]] = {
    "nailong": (
        "我是奶龙，我才是奶龙！今天的鸡腿都是我的！",
        "干啥啥不行，干饭第一名，鸡腿快端上来！",
        "我的大肚肚真的很酷酷，快夸我两句！",
        "今夜星光闪闪，我爱你的心满满，我的特长是卖萌！",
        "小七别藏零食啦，奶龙的鼻子比雷达还灵！",
        "拍拍大肚肚，烦恼统统弹飞，今天也要开心干饭！",
        "社会我龙哥，霸气侧漏，谁不服咱俩比比谁吃得多！",
        "奶龙天线信号满格，检测到本群今天含奶量严重超标！",
        "暴暴龙又来找茬？哼，看我一个圆肚肚把他弹回老家！",
        "别卷啦别卷啦，先跟着奶龙去吃顿热乎的大餐吧！",
    ),
    "naiwa": (
        "哦齁齁齁哈哈哈哈，今天也要在荷叶上躺平！",
        "别催了别催了，奶蛙刚扣完篮正在歇着呢！",
        "呱！池塘前排荷叶给你留好了，有空过来一起吃瓜！",
        "西格玛奶蛙从不回头看爆炸，只管优雅地斜眼看世界呱！",
        "听见好笑的事就大声笑出来，奶蛙陪你笑到下班！",
        "下雨听雨，天晴晒背，今天荷塘不考核蛙跳，安心摸鱼呱！",
        "奶龙负责在食堂抢鸡腿，奶蛙负责在群里给大家捧场呱！",
        "小蹦一下就能过关，今天不用跳得最远，落地稳就行呱！",
        "池塘水波平静，奶蛙已经开启低功耗省电模式啦！",
        "哦齁齁齁，今天群里谁最会整活，奶蛙先给你鼓个掌！",
    ),
}


def format_prediction(prediction: Prediction) -> str:
    display_label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    confidence = f"{prediction.confidence:.1%}"
    if not prediction.accepted:
        uncertainty = f"我不太确定。最高候选是「{display_label}」，置信度 {confidence}。"
        if is_milky_other(prediction):
            return f"{other_reaction(prediction)} {uncertainty}"
        return uncertainty
    if prediction.label == "other":
        return f"{other_reaction(prediction)} 识别结果：其他。置信度 {confidence}。"
    return f"识别结果：{display_label}。置信度 {confidence}。"


def quote_source_label(source: str) -> str:
    return {
        "naiva-abstract": "语录档案",
        "public-abstract": "公开语料蒸馏",
        "gengwiki": "梗Wiki",
        "cnmeme-remix": "梗大全二创",
    }.get(source, "语录档案")


def quote_attribution(*, source: str, speaker: str) -> str | None:
    """梗大全二创的虚构发言人只是生成素材，不作为署名展示。"""
    if source == "cnmeme-remix":
        return None
    return f"{speaker} · {quote_source_label(source)}"


def milk_concentration(prediction: Prediction) -> int:
    """用模型奶概率和可见黄色占比合成奶含量，所有文案与卡片使用同一读数。"""
    return combined_milk_concentration(prediction.scores, prediction.yellow_ratio)


def is_milky_other(prediction: Prediction) -> bool:
    """沿用“有点奶”的分界，以模型奶概率和黄色占比的加权读数判断疑似漏识别。

    “其他”也可能因置信度不足而未被接受，所以不以 accepted 限制这类怀疑语气。
    """
    return prediction.label == "other" and milk_concentration(prediction) >= OTHER_MILKY_THRESHOLD


def other_reaction(prediction: Prediction) -> str:
    reactions = OTHER_MILKY_REACTIONS if is_milky_other(prediction) else OTHER_REACTIONS
    return secrets.choice(reactions)


def format_concentration(prediction: Prediction, *, corrected: bool = False) -> str:
    """奶龙浓度检测仪：把识别置信度包装成一句分级吐槽，仅用于 @机器人 的娱乐回复。"""
    percent = milk_concentration(prediction)
    display_label = DISPLAY_LABELS.get(prediction.label, prediction.label)
    if is_milky_other(prediction):
        verdict = (
            "奶含量是娱乐读数，分类以人工纠正为准。"
            if corrected
            else "奶味有点可疑，可能是没认出来的奶龙或奶蛙。"
        )
    elif percent >= 90:
        verdict = f"纯度爆表！纯正{display_label}血统，建议立刻收藏。"
    elif percent >= 65:
        verdict = f"奶味浓郁，{display_label}认证通过。"
    elif percent >= 40:
        verdict = "有点奶，但不够纯，再加把劲。"
    else:
        verdict = "查无此奶，这含量约等于清水。"
    return f"🥛 奶龙浓度检测仪\n本图奶含量 {percent}%\n{verdict}"


def format_rarity(rarity: Rarity) -> str:
    """把稀有度评级拼成一行展示，附带这张图在群里出现过多少次。"""
    return (
        f"稀有度：{rarity.stars_text} {rarity.name}"
        f"（{rarity.note}，群里出现过 {rarity.seen_count} 次）"
    )


def format_existing_observation(
    observation: ObservationRecord,
    prediction: Prediction,
) -> str:
    if observation.asset.corrected:
        display_label = DISPLAY_LABELS[observation.asset.label]
        return f"这张图已经确认是{display_label}，图鉴编号 #{observation.asset.id:04d}。"
    return format_prediction(prediction)


def format_mention_reply(
    observation: ObservationRecord,
    prediction: Prediction,
    rarity: Rarity | None,
) -> str:
    """@机器人识别一张图时的完整回复：识别结论 + 奶龙浓度，奶图再附稀有度。

    识别结论尊重人工纠正和模型置信度，浓度和稀有度作为附加娱乐信息。
    """
    lines = [
        format_existing_observation(observation, prediction),
        format_concentration(prediction, corrected=observation.asset.corrected),
    ]
    if rarity is not None:
        lines.append(format_rarity(rarity))
    return "\n".join(lines)


def parse_correction_command(text: str) -> str | None:
    match = CORRECTION_PATTERN.fullmatch(text.strip())
    return COMMAND_LABELS[match.group(1)] if match else None


def is_daily_stats_command(text: str) -> bool:
    return text.strip() in {"今日含奶量", "含奶量"}


def is_catalog_command(text: str) -> bool:
    return text.strip() in {"奶龙图鉴", "查看奶龙图鉴", "打开奶龙图鉴"}


def is_random_milk_command(text: str) -> bool:
    return text.strip() in {"随机奶图", "来张奶图", "来张随机奶图"}


def is_hdr_milk_command(text: str) -> bool:
    return text.strip().lower() in {"hdr奶图", "hdr奶龙", "来张hdr奶图"}


def parse_milk_avatar_command(text: str) -> str | None:
    match = re.search(r"(?:^|\s)(奶龙化|奶蛙化)(?:\s|$)", text.strip())
    if match is None:
        return None
    return "nailong" if match.group(1) == "奶龙化" else "naiwa"


def parse_speech_command(text: str) -> str | None:
    match = re.fullmatch(r"奶龙说(?:[\s：:]+(.*))?", text.strip(), flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def parse_naiwa_speech_command(text: str) -> str | None:
    stripped = text.strip()
    if stripped == "奶蛙大笑":
        return "哈哈哈哈哈哈哈哈！"
    match = re.fullmatch(r"奶蛙说(?:[\s：:]+(.*))?", stripped, flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def parse_nainiang_speech_command(text: str) -> str | None:
    match = re.fullmatch(r"奶娘说(?:[\s：:]+(.*))?", text.strip(), flags=re.DOTALL)
    return (match.group(1) or "").strip() if match else None


def is_help_command(text: str) -> bool:
    return text.strip().lower() in {"help", "/help", "帮助", "/帮助", "使用帮助", "奶龙帮助"}


def is_help_request(text: str, *, mentioned_bot: bool, chat_type: str = "group") -> bool:
    return (mentioned_bot or chat_type == "p2p") and is_help_command(text)


def mentioned_user_ids(
    message,
    *,
    body_text: str | None = None,
) -> list[tuple[str, str | None]]:
    """取同条消息里被 @ 的普通用户，排除机器人和无身份的 mention。

    飞书 SDK 会把 @ 解析成带 open_id 的 Mention，不依赖正文里的显示名或占位符。
    个别事件会漏标机器人 mention 的 is_bot；此时 body_text 已去掉当前机器人的
    @，只保留仍出现在正文中的目标用户，避免把机器人自己当成查询对象。
    """
    users: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    visible_text = body_text if getattr(message, "mentioned_bot", False) else None
    mentions = tuple(getattr(message, "mentions", ()))
    for mention in mentions:
        open_id = getattr(mention, "open_id", None)
        name = getattr(mention, "name", None)
        if (
            not isinstance(open_id, str)
            or not open_id
            or getattr(mention, "is_bot", False)
            or (
                getattr(message, "mentioned_bot", False)
                and len(mentions) == 1
            )
            or (
                visible_text is not None
                and isinstance(name, str)
                and name
                and name not in visible_text
            )
            or open_id in seen
        ):
            continue
        seen.add(open_id)
        users.append((open_id, name if isinstance(name, str) and name else None))
    return users


def format_milk_family_check(
    display_name: str,
    member: MilkFamilyMember | None,
) -> str:
    if member is None:
        return f"{display_name} 还没被我认到是奶家人，先在群里冒个泡吧。"
    return f"{display_name} 是奶家人，接一张奶图。"


def milk_nickname_variants(display_name: str) -> tuple[str, ...]:
    """奶字可以替换任意位置，也可以加在名字前后；已有奶字保留主体。"""
    name = "".join(display_name.split())
    if not name:
        return ()
    if "奶" in name:
        return (name,)
    if len(name) == 1:
        return (f"奶{name}",)
    replaced = (
        "".join("奶" if index == chosen else char for index, char in enumerate(name))
        for chosen in range(len(name))
    )
    return tuple(dict.fromkeys((*replaced, f"奶{name}", f"{name}奶")))


def make_milk_name(display_name: str) -> str | None:
    """随机选一种奶字位置，入群和主动求赐名使用同一规则。"""
    variants = milk_nickname_variants(display_name)
    return secrets.choice(variants) if variants else None


def is_milk_name_grant_for_other_command(text: str) -> bool:
    """只认“给某人求赐名”，避免普通 @ 群友时意外替对方换名。"""
    compact = "".join(text.split())
    return "给" in compact and compact.endswith("求赐名")


def is_milk_name_command(text: str) -> bool:
    compact = "".join(text.split())
    if compact == "求赐名":
        return True
    if not compact or len(compact) > 28 or "@" in compact:
        return False
    if compact.startswith("取奶名") or is_milk_name_grant_for_other_command(text):
        return False
    # 兼容自然口语求换奶名，例如「给我换个奶名呢 神经一点的」「帮我换个奶名」「重新赐个名」。
    return bool(
        re.search(
            r"(?:给我|帮我|替我|我要|我想|来个|再)?"
            r"(?:换|改|重抽|重新取|重新起|重新赐|赐|取|起)(?:一?个)?(?:新)?(?:奶名|名)",
            compact,
        )
        and ("奶名" in compact or "赐" in compact)
    )


def parse_custom_milk_name_command(text: str) -> str | None:
    """识别自选名字命令；保留名字内空格，单独发送命令时返回空串提示用法。"""
    text = text.strip()
    if text == "取奶名":
        return ""
    match = re.fullmatch(r"取奶名(?:\s+|[：:]\s*)(.*)", text, re.DOTALL)
    return match.group(1).strip() if match else None


def milk_name_options(
    original_name: str, *, meme_titles: tuple[str, ...] = (), meme_names: tuple[str, ...] = (),
) -> Iterator[str]:
    """有安全梗素材时 35% 抽互联网二创，其余保留原长短名分布。

    梗名候选随机排序后逐个查重，全部占用时回到普通长短名分布。
    存储层继续排除当前和历史奶名；是否换已有名由 replace_existing 决定。
    """
    if not milk_nickname_variants(original_name):
        raise ValueError("Original name must not be empty")
    seen: set[str] = set()
    if (meme_titles or meme_names) and secrets.randbelow(100) < 35:
        meme_candidates = list(dict.fromkeys((*map(meme_milk_name, meme_titles), *meme_names)))
        secrets.SystemRandom().shuffle(meme_candidates)
        seen.update(meme_candidates)
        yield from meme_candidates
    long_form = secrets.randbelow(100) < MILK_NAME_LONG_PERCENT
    styles = (
        ("prefix", "foreign", "foreign_milk", "title", "title_name")
        if long_form
        else ("animal", "suffix", "nickname", "variant")
    )
    for _ in range(96):
        style = secrets.choice(styles)
        if long_form:
            base_name = make_milk_name(original_name)
            if style == "prefix":
                candidate = f"{secrets.choice(MILK_NAME_PREFIXES)} {base_name}"
            elif style == "foreign":
                candidate = (
                    f"{secrets.choice(MILK_NAME_FOREIGN)}·"
                    f"{secrets.choice(MILK_NAME_CHARACTERS)}·{base_name}"
                )
            elif style == "foreign_milk":
                candidate = (
                    f"{secrets.choice(MILK_NAME_FOREIGN)}·{secrets.choice(MILK_NAME_TITLES)}"
                )
            elif style == "title":
                candidate = secrets.choice(MILK_NAME_TITLES)
            else:
                candidate = f"{secrets.choice(MILK_NAME_TITLES)}·{base_name}"
        elif style == "animal":
            candidate = secrets.choice(MILK_NAME_ANIMALS)
        elif style == "suffix":
            candidate = secrets.choice(MILK_NAME_SUFFIXES)
        elif style == "nickname":
            candidate = make_milk_name(original_name)
            # 保留首次原昵称的映射，但不把一大串昵称直接当作新奶名。
            if candidate is None or not 2 <= len(candidate) <= MILK_NAME_MAX_LENGTH:
                candidate = secrets.choice(MILK_NAME_VARIANTS)
        else:
            candidate = secrets.choice(MILK_NAME_VARIANTS)
        # 单次分配不反复查询同一个候选；数据库仍负责跨用户、跨请求的去重。
        if candidate not in seen:
            seen.add(candidate)
            yield candidate


def format_milk_name_grant(
    original_name: str, milk_name: str, *, original_name_known: bool = True,
) -> str:
    mapping = (
        f"{original_name} → {milk_name}，已经记住啦。"
        if original_name_known
        else "奶名已经记住啦。"
    )
    return (
        f"你的奶名是「{milk_name}」🥛\n"
        f"{mapping}\n"
        "想换一个，再求赐名就行。"
    )


def format_milk_name_for_other(display_name: str, milk_name: str, *, existing: bool) -> str:
    if existing:
        return f"{display_name} 是奶家人，是你【{milk_name}】。"
    return f"{display_name} 已入奶籍，奶名是【{milk_name}】。"


def format_milk_name_welcome(entries: list[tuple[str, str]]) -> str:
    """合并同一批入群事件，避免转群或批量拉人时刷屏。"""
    if len(entries) == 1:
        display_name, milk_name = entries[0]
        if display_name == milk_name:
            return f"新奶友「{display_name}」进群，本来就带奶，奶名不用改。"
        return f"新奶友「{display_name}」进群，奶名已定：{milk_name}。"
    shown = "、".join(f"{display_name}→{milk_name}" for display_name, milk_name in entries[:5])
    suffix = f"等 {len(entries)} 位" if len(entries) > 5 else ""
    return f"新奶友进群，今日奶名：{shown}{suffix}。"


def format_milk_name_speech(milk_name: str) -> str:
    return secrets.choice((
        f"奶龙赐名！从今天起，你的奶名就是，{milk_name}！",
        f"鸡腿敲章，奶籍生效！以后就叫你，{milk_name}！",
        f"奶龙认真想了一下，决定赐你奶名，{milk_name}！",
        f"欢迎加入奶家人！你的新名字是，{milk_name}！",
        f"天线灵光一闪！奶龙宣布你正式获封，{milk_name}！",
        f"小七已经帮你写进奶家族花名册啦，以后你就是，{milk_name}！",
        f"拍拍圆肚肚，好运大放送！从今往后就叫你，{milk_name}！",
        f"全群奶家人鼓掌欢迎，新登场的这位名叫，{milk_name}！",
        f"奶龙嚼完半根鸡腿想出的神仙好名，请签收，{milk_name}！",
        f"含奶量质检通过！今日特赐闪亮奶名，{milk_name}！",
    ))


def format_milk_kinship_speech(
    inviter: tuple[str | None, str], newcomers: list[tuple[str | None, str]], blessing: str,
) -> str:
    inviter_real, inviter_milk = inviter
    spoken = f"结奶亲啦！邀请人{inviter_real}，奶名{inviter_milk}。" if inviter_real else (
        f"结奶亲啦！邀请人的奶名是{inviter_milk}。"
    )
    for index, (real_name, milk_name) in enumerate(newcomers):
        entry = (
            f"新奶友{real_name}，奶名{milk_name}。"
            if real_name
            else f"新奶友，奶名{milk_name}。"
        )
        remaining = len(newcomers) - index
        suffix = f"还有{remaining}位新奶友，请看卡片。"
        if len(spoken + entry) > MAX_SPEECH_CHARS or (
            remaining > 1 and len(spoken + entry + suffix) > MAX_SPEECH_CHARS
        ):
            spoken += suffix
            break
        spoken += entry
    if len(spoken + blessing) <= MAX_SPEECH_CHARS:
        spoken += blessing
    return spoken[:MAX_SPEECH_CHARS]


def format_milk_name_welcome_speech(
    entries: list[tuple[str, str]], voice: str = "nailong",
) -> str:
    prefixes = {
        "nailong": (
            "欢迎新奶友！奶龙赐名：",
            "新朋友来啦！鸡腿敲章，今日奶名是：",
            "奶龙点名！从今天起，你们就叫：",
            "奶龙带着鸡腿来迎接新朋友啦！你们的奶名是：",
            "欢迎来到奶家人！奶龙宣布，你们的新名字是：",
            "让奶龙看看是谁来啦！今天赐名：",
            "奶龙抱紧鸡腿跑来迎新啦！今日奶名是：",
            "鸡腿还没吃完，新朋友先安排上！你们就叫：",
            "奶龙从圆滚滚的肚皮后面探出头来，宣布：",
            "奶龙听说有新人，端着饭碗就赶来了！赐名：",
            "今天不减肥，先给新奶友取名字！你们叫：",
            "奶龙把小七喊来一起见证，新奶友名叫：",
            "奶龙摇着小尾巴欢迎大家！今日奶名：",
            "一口鸡腿一口奶名，奶龙宣布你们叫：",
            "奶龙肚子咕噜一声，灵感来了！赐名：",
            "奶龙从表情包里滚出来迎新啦！你们叫：",
            "奶龙端起小饭碗，郑重宣布新奶友名叫：",
            "奶龙的鸡腿雷达发现新朋友！今日赐名：",
            "谁把新奶友带来啦？奶龙决定叫你们：",
            "奶龙拍了拍圆肚皮，新名字已经想好啦：",
            "奶龙胖嘟嘟地挤到前排，宣布你们叫：",
            "奶龙决定少吃一口，把时间留给赐名！你们叫：",
            "奶龙守住鸡腿，也守住新奶友！今日奶名是：",
        ),
        "naiwa": (
            "呱！奶蛙来欢迎新朋友啦！你们的奶名是：",
            "新奶友到啦！奶蛙蹲在荷叶上宣布：",
            "奶蛙点名！从今天起，你们就叫：",
            "欢迎加入奶家人！奶蛙为你们赐名：",
            "荷叶晃一晃，新朋友登场！今日奶名是：",
            "奶蛙已经笑着等半天啦！你们的新名字是：",
            "奶蛙捧腹大笑着来迎新啦！你们就叫：",
            "奶蛙一个蛙跳落在群里，宣布今日奶名：",
            "呱声一响，新奶友登场！奶蛙赐名：",
            "奶蛙蹲稳荷叶，认真给大家取名：",
            "奶蛙笑得肚子疼，也没忘记欢迎新人！你们叫：",
            "奶蛙开启战斗模式，只为抢先赐名：",
            "上掌下拳准备完毕，奶蛙宣布新名字：",
            "奶蛙似笑非笑地看了一眼，决定叫你们：",
            "荷叶今天有点挤，因为新奶友叫：",
            "奶蛙从池塘边飞奔而来，呱一声赐名：",
            "奶蛙把笑声收一收，郑重宣布你们叫：",
            "一声呱，两声呱，新奶友的名字是：",
            "奶蛙抱着肚子滚了一圈，灵感来了！赐名：",
            "奶蛙占好最佳荷叶位置，欢迎新朋友：",
            "奶蛙呱呱点名，今天来的新奶友叫：",
            "奶蛙蹲了半天，终于等到你们啦！赐名：",
            "奶蛙笑声已经就位，新奶友名字也定了：",
        ),
    }
    prefix = secrets.choice(prefixes[voice])
    invitation = secrets.choice((
        "！欢迎加入奶家人，鸡腿和荷叶都给你留位置啦！",
        "！快来抽奶签，看看今天是鸡腿运还是荷叶运！",
        "！有空来猜图，看看你能不能分清奶龙和奶蛙！",
        "！先领一张随机奶图，正式开启含奶生活吧！",
        "！从今天起一起吃鸡腿、蹲荷叶、捧腹大笑吧！",
        "！奶家族现在足足有六十五位成员，快来开个盲盒认识一下！",
        "！想看今天守护你的奶家人是谁，记得发一句今日奶运哦！",
        "！平时没事多冒泡，奶龙和奶蛙随时准备陪你斗嘴！",
        "！群里好玩的功能超多，发个帮助就能解锁全部奶系玩法！",
        "！快把压箱底的表情包掏出来，咱们一起把含奶量拉满！",
    ))
    spoken: list[str] = []
    for _, milk_name in entries:
        candidate = "、".join((*spoken, milk_name))
        remaining = len(entries) - len(spoken) - 1
        suffix = f"，还有{remaining}位奶友" if remaining else ""
        if len(prefix + candidate + suffix + invitation) > MAX_SPEECH_CHARS:
            break
        spoken.append(milk_name)
    remaining = len(entries) - len(spoken)
    suffix = f"，还有{remaining}位奶友" if remaining else ""
    return f"{prefix}{'、'.join(spoken)}{suffix}{invitation}"


def is_guess_start_command(text: str) -> bool:
    return text.strip() in {"猜图", "盲盒猜图", "来一局", "猜一猜"}


def is_guess_reveal_command(text: str) -> bool:
    return text.strip() in {"公布答案", "揭晓答案", "公布"}


def is_guess_ranking_command(text: str) -> bool:
    return text.strip() in {"猜图榜", "猜图排行榜", "猜图积分榜"}


def is_hunter_ranking_command(text: str) -> bool:
    return text.strip() in {"奶龙猎人榜", "猎人榜", "奶图猎人榜"}


def is_milk_fortune_command(text: str) -> bool:
    # 两种角色的别名都抽同一份日签，不用换命令刷角色或刷分。
    return text.strip() in {"今日奶运", "奶运", "奶龙签", "奶蛙签", "抽奶签"}


def format_milk_fortune(
    fortune: MilkFortune,
    *,
    day: str,
    milk_name: str | None = None,
    quote_text: str | None = None,
    quote_source: str | None = None,
) -> str:
    headline = f"{milk_name}，{fortune.headline}" if milk_name else fortune.headline
    quote = ""
    if quote_text:
        quote = f"今日语录：{quote_text}\n"
        if quote_source:
            quote += f"{quote_source}\n"
        quote += "\n"
    extras: list[str] = []
    if fortune.keyword:
        extras.append(f"关键词：{fortune.keyword}")
    if fortune.mood:
        extras.append(f"今日状态：{fortune.mood}")
    if fortune.lucky_companion:
        extras.append(f"守护奶家人：{fortune.lucky_companion}")
    if fortune.lucky_color:
        extras.append(f"幸运色：{fortune.lucky_color}")
    extra_block = ("\n".join(extras) + "\n") if extras else ""
    message_line = f"签语：{fortune.message}\n" if fortune.message else ""
    return (
        f"今日奶运：{fortune.title}\n"
        f"{day} · {fortune.character}签 · {fortune.set_name}「{fortune.face}」\n"
        f"{headline}\n\n"
        f"{quote}"
        f"奶气值 {fortune.score} · 接梗力 {fortune.banter} · "
        f"{fortune.special_luck_label} {fortune.special_luck}\n"
        f"宜：{fortune.good}\n"
        f"忌：{fortune.avoid}\n"
        f"幸运物：{fortune.lucky_item}\n"
        f"{extra_block}"
        f"{message_line}\n"
        f"今日小事件：{fortune.daily_event}\n\n"
        "已存入本群收藏册 · 同一天结果固定 · 仅供娱乐"
    )


def format_fortune_collection(
    collection: FortuneCollection, *, history: bool = False, milk_name: str | None = None,
) -> str:
    title = "奶签历史" if history else "奶签收藏册"
    greeting = f"\n{milk_name}，这是你的奶签收藏。" if milk_name else ""
    if not collection.total:
        return f"{title}{greeting}\n还没有收藏的奶签。发送「今日奶运」，抽到的签会自动保存。"
    lines = [
        f"{title}{greeting}",
        f"累计抽签 {collection.total} 天 · 签面 {len(collection.faces)}/{len(FORTUNE_FACES)}",
        f"当前连签 {collection.streak} 天 · 最长连签 {collection.longest_streak} 天", "",
    ]
    if not history:
        for name, faces in FORTUNE_SETS.items():
            collected = [face for face in faces if face in collection.faces]
            missing = [face for face in faces if face not in collection.faces]
            lines.append(f"{name} {len(collected)}/{len(faces)}")
            lines.append("已收：" + ("、".join(collected) or "暂无"))
            if missing:
                lines.append("待收：" + "、".join(missing))
            lines.append("")
        badges = []
        if collection.longest_streak >= 3:
            badges.append("三日奶友")
        if collection.longest_streak >= 7:
            badges.append("一周不掉奶")
        if collection.longest_streak >= 30:
            badges.append("满月奶友")
        badges.extend(f"{name}集齐" for name in collection.completed_sets)
        lines.extend(["收藏徽章：" + ("、".join(badges) or "继续抽签，集签面或连签可解锁。"), ""])
    lines.append(f"最近奶签 · 第 {collection.page}/{collection.pages} 页")
    lines.extend(
        f"{entry.day}  {entry.fortune.face} · {entry.fortune.title} · {entry.fortune.score} 分"
        for entry in collection.entries
    )
    lines.extend(["", "发送「奶签历史 2」翻页；「奶签详情 2026-11-04」回看完整签文。"])
    return "\n".join(lines)


def parse_fortune_collection_command(text: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"(奶签收藏册|收藏册|奶签历史|奶签详情)(?:\s+(.*))?", text.strip())
    return (match[1], (match[2] or "").strip()) if match else None


def _strip_mention_tokens(text: str, message) -> str:
    """清除飞书 @_user_N 占位符与 @昵称 文本，只保留指令后的纯参数内容。"""
    cleaned = re.sub(r"@_user_\d+", "", text)
    for mention in getattr(message, "mentions", ()) or ():
        key = getattr(mention, "key", None)
        if key:
            cleaned = cleaned.replace(key, "")
        name = getattr(mention, "name", None)
        if name:
            cleaned = cleaned.replace(f"@{name}", "")
    return cleaned.strip()


def parse_milk_family_album_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"奶家族图鉴", "我的奶家族", "盲盒图鉴", "图鉴收集册", "奶家族收集册"}:
        return ("album", "")
    if stripped in {"图鉴榜", "奶家族榜", "盲盒榜", "收集榜"}:
        return ("board", "")
    gift_match = re.fullmatch(
        r"(?:送盲盒|赠送盲盒|送奶家族)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if gift_match:
        return ("gift", (gift_match.group(1) or "").strip())
    return None


def parse_silhouette_command(text: str) -> str | None:
    stripped = text.strip()
    if stripped in {"猜剪影", "剪影猜猜看", "剪影猜奶家族", "剪影猜角色", "来局剪影"}:
        return "start"
    if stripped in {"公布剪影答案", "揭晓剪影", "剪影答案", "公布剪影"}:
        return "reveal"
    if stripped in {"剪影榜", "猜剪影榜", "剪影排行"}:
        return "board"
    return None


def parse_milk_brawl_command(text: str) -> tuple[str, str] | None:
    stripped = text.strip()
    if stripped in {"鸡腿榜", "大乱斗榜", "决斗榜", "鸡腿富豪榜", "乱斗榜"}:
        return ("board", "")
    match = re.fullmatch(
        r"(?:(?:@\S+\s+)*)(?:奶家族大乱斗|大乱斗|决斗|抢鸡腿|打一架|PK|pk)(?:(?:[\s：:]+|(?=@))(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if match:
        return ("brawl", (match.group(1) or "").strip())
    return None


def parse_free_kinship_command(text: str) -> tuple[str, str] | None:
    """解析 1v1 自由结奶亲、断奶亲、看奶蛋/孵奶蛋指令（兼容飞书各种 @ 提及前缀与口语写法）。"""
    stripped = re.sub(r"@_user_\d+", "", text)
    stripped = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", stripped).strip()
    if not stripped:
        return None
    compact = re.sub(r"[\s！!。？?~～，,：:]+", "", stripped)
    if compact in {"断奶亲", "解除奶亲", "和离", "奶亲和离", "取消奶亲"} or (
        len(stripped) <= 30 and re.search(r"(?:断奶亲|解除奶亲|奶亲和离|取消奶亲)", stripped)
    ):
        return ("dissolve", "")
    if compact in {
        "孵蛋", "孵奶蛋", "敲奶蛋", "敲蛋", "看奶蛋", "我的奶蛋",
        "奶蛋", "我的奶亲", "奶亲状态", "查奶亲", "奶蛋状态",
    } or (
        len(stripped) <= 30
        and re.search(
            r"(?:孵奶蛋|敲奶蛋|看奶蛋|我的奶蛋|我的奶亲|奶亲状态|查奶亲|奶蛋状态)",
            stripped,
        )
    ):
        return ("egg", "")
    propose_match = re.search(
        r"(?:结奶亲|求奶亲|自由结奶亲|结为奶亲)(?:[\s：:]*(.*))?",
        stripped,
        flags=re.DOTALL,
    )
    if propose_match and len(stripped) <= 80:
        return ("propose", (propose_match.group(1) or "").strip())
    return None


def parse_guess_answer(text: str) -> str | None:
    """把「奶龙」「猜奶蛙」「是奶龙」这类抢答解析成内部标签，其它文本返回 None。"""
    match = GUESS_ANSWER_PATTERN.fullmatch(text.strip())
    return GUESS_ANSWER_LABELS[match.group(1)] if match else None


def format_guess_prompt(*, mentioned_answers: bool = False) -> str:
    answer_instruction = "@我后发" if mentioned_answers else "直接发"
    return (
        "🎲 盲盒猜图开始！\n"
        "这是打了码的局部，猜猜它是奶龙、奶蛙还是其他？"
        f"{answer_instruction}「奶龙」「奶蛙」或「其他」抢答，首答对者得 1 分。"
    )


def format_guess_correct(result: GuessResult, display_name: str) -> str:
    answer = DISPLAY_LABELS.get(result.answer, result.answer)
    return f"🎉 {display_name} 抢答正确！答案是{answer}，积 1 分。发「猜图」再来一局。"


def format_guess_wrong() -> str:
    return "答错了，再想想～（答案保密，让别人也猜猜）"


def format_guess_already_settled() -> str:
    return "这一局已经被抢答啦，发「猜图」开新的一局。"


def format_guess_no_assets() -> str:
    return "图鉴里还没有可用的奶图，先让大家多发几张再来玩吧。"


def format_guess_reveal(round_: GuessRound) -> str:
    answer = DISPLAY_LABELS.get(round_.answer, round_.answer)
    return f"本局答案揭晓：这是{answer}（图鉴 #{round_.asset.id:04d}）。发「猜图」开新的一局。"


def format_guess_no_open_round() -> str:
    return "现在没有进行中的猜图，发「猜图」开一局吧。"


def format_guess_ranking(rankings: list[GuessRanking]) -> str:
    if not rankings:
        return "还没有人上榜，发「猜图」开一局，抢答得分。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 猜图积分榜"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.score} 分")
    return "\n".join(lines)


def format_hunter_ranking(rankings: list[HunterRanking]) -> str:
    if not rankings:
        return "还没有人上榜。发奶龙或奶蛙图被收进图鉴，就能成为首发猎人。"
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏹 奶龙猎人榜（首发入典数）"]
    for index, ranking in enumerate(rankings):
        prefix = medals[index] if index < len(medals) else f"{index + 1}."
        lines.append(f"{prefix} {ranking.display_name}：{ranking.discovered} 张")
    return "\n".join(lines)


def parse_daily_report_time(value: str) -> time:
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError as error:
        raise argparse.ArgumentTypeError("daily report time must use HH:MM") from error


def should_broadcast_annual_report(now: datetime) -> bool:
    """判断当前时间是否到达年度报告全群定时推送窗口（默认 12 月 30 日 10:30 起）。"""
    date_override = os.getenv("ANNUAL_REPORT_BROADCAST_DATE", "").strip()
    month = DEFAULT_ANNUAL_BROADCAST_MONTH
    day = DEFAULT_ANNUAL_BROADCAST_DAY
    if re.fullmatch(r"\d{2}-\d{2}", date_override):
        with suppress(ValueError):
            m, d = (int(part) for part in date_override.split("-", 1))
            if 1 <= m <= 12 and 1 <= d <= 31:
                month, day = m, d
    if now.month != month or now.day != day:
        return False
    time_override = os.getenv("ANNUAL_REPORT_BROADCAST_TIME", "").strip()
    trigger_time = DEFAULT_ANNUAL_BROADCAST_TIME
    if time_override:
        with suppress(ValueError):
            trigger_time = parse_daily_report_time(time_override)
    return now.time() >= trigger_time


def parse_asset_ids(value: str) -> list[int]:
    if not value.strip():
        return []
    try:
        asset_ids = [int(item.strip()) for item in value.split(",") if item.strip()]
    except ValueError as error:
        raise argparse.ArgumentTypeError(
            "catalog baseline asset IDs must be comma-separated integers"
        ) from error
    if any(asset_id <= 0 for asset_id in asset_ids):
        raise argparse.ArgumentTypeError(
            "catalog baseline asset IDs must be positive integers"
        )
    return list(dict.fromkeys(asset_ids))


def parse_douyin_search_keywords(value: str) -> tuple[str, ...]:
    """解析逗号或换行分隔的话题；# 前缀仅作展示习惯，不传入抖音搜索接口。"""
    keywords = tuple(
        dict.fromkeys(
            item.strip().lstrip("#").strip()
            for item in re.split(r"[\n,]+", value)
            if item.strip().lstrip("#").strip()
        )
    )
    if not keywords:
        raise argparse.ArgumentTypeError("at least one Douyin search keyword is required")
    if len(keywords) > 10:
        raise argparse.ArgumentTypeError("at most 10 Douyin search keywords are allowed")
    return keywords


def parse_douyin_topic_request(text: str) -> tuple[str, ...]:
    """提取 @机器人消息中的 #话题；最多三项，避免一次请求过多搜索词。"""
    return tuple(dict.fromkeys(match.group(1) for match in DOUYIN_TOPIC_PATTERN.finditer(text)))[:3]


def has_direct_image(message) -> bool:
    return any(resource.type in {"image", "sticker"} for resource in message.resources)


def should_reply_media_error(*, mentioned_bot: bool, chat_type: str) -> bool:
    # 群聊里没 @ 机器人的图片属于自动识别，出错时只记日志，避免在群里刷报错。
    return mentioned_bot or chat_type == "p2p"


def media_response_mode(
    *,
    mentioned_bot: bool,
    chat_type: str,
    label: str,
) -> Literal["prediction", "chain", "silent"]:
    if mentioned_bot:
        return "prediction"
    if label in {"nailong", "naiwa"}:
        return "chain"
    if chat_type == "p2p":
        return "prediction"
    return "silent"


def format_daily_stats(stats: DailyStats) -> str:
    return (
        f"今日含奶量：{stats.milk_percent}%\n"
        f"奶龙 {stats.nailong} · 奶蛙 {stats.naiwa} · 其他 {stats.other}\n"
        f"今日共识别 {stats.total} 张图片/表情，新收录奶龙 {stats.new_nailong} 张。"
    )


def parse_correction_card_action(
    value: Any,
) -> tuple[int, str, str | None] | None:
    if not isinstance(value, dict) or value.get("action") != "correct_label":
        return None
    observation_id = value.get("observation_id")
    label = value.get("label")
    if isinstance(observation_id, bool) or not isinstance(observation_id, int):
        return None
    if observation_id <= 0 or label not in COMMAND_LABELS.values():
        return None
    image_key = value.get("image_key")
    if not isinstance(image_key, str) or not image_key.startswith("img_"):
        image_key = None
    return observation_id, label, image_key


def _normalize_command_intent(text: str) -> str:
    normalized = re.sub(r"[\s，。,.！!？?：:/_#@\-]+", "", text.casefold())
    for filler in ("帮我", "给我", "我想", "请", "一下", "怎么", "如何", "命令", "指令"):
        normalized = normalized.replace(filler, "")
    return normalized


def parse_help_section(text: str) -> str | None:
    topic = re.sub(
        r"^(?:/?help|/?帮助|使用帮助|奶龙帮助)[\s：:]*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    normalized = _normalize_command_intent(topic)
    if not normalized:
        return None
    for section, aliases in HELP_SECTION_ALIASES.items():
        if any(
            normalized == _normalize_command_intent(alias)
            or _normalize_command_intent(alias) in normalized
            for alias in aliases
        ):
            return section
    return None


def suggest_command(
    text: str,
    *,
    exclude_commands: frozenset[str] | set[str] = frozenset(),
    min_score: float = 0.58,
) -> tuple[str, str, str] | None:
    normalized = _normalize_command_intent(text)
    if len(normalized) < 2 or len(normalized) > 40 or "http" in text.casefold():
        return None
    best: tuple[float, str, str, str] | None = None
    for command, description, section, aliases in COMMAND_INTENTS:
        if command in exclude_commands:
            continue
        for candidate in (command, *aliases):
            target = _normalize_command_intent(candidate)
            score = (
                1.0
                if normalized == target
                else 0.9
                if min(len(normalized), len(target)) >= 2
                and (normalized in target or target in normalized)
                else SequenceMatcher(None, normalized, target).ratio()
            )
            if best is None or score > best[0]:
                best = (score, command, description, section)
    if best is None or best[0] < min_score:
        return None
    return best[1], best[2], best[3]


def normalize_colloquial_command(text: str) -> str:
    """剥离不可见字符与单个前导 / 并将高频短口语归一化为标准指令，减轻飞书与 QQ 背指令负担。"""
    stripped = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text).strip()
    if stripped != text:
        text = stripped
    if stripped.startswith("/") and not stripped.startswith("//"):
        stripped = stripped[1:].strip()
        text = stripped
    if not stripped or len(stripped) > 12:
        return text
    cleaned = re.sub(r"^(?:帮我|给我|我想|来个|请)", "", stripped)
    cleaned = re.sub(r"[！!。？?~～\s]+$", "", cleaned)
    return COLLOQUIAL_COMMAND_ALIASES.get(cleaned, text)


def format_catalog_caption(stats: CatalogStats, shown: int) -> str:
    return (
        f"共收录 {stats.total} 张：奶龙 {stats.nailong} · 奶蛙 {stats.naiwa}。"
        f"今日新增 {stats.today_new} 张，"
        f"当前展示最近 {shown} 张。"
    )


def format_chain_caption(observation: ObservationRecord) -> str:
    if observation.asset.label == "nailong":
        if observation.is_new_asset and observation.asset.origin == "collected":
            return f"奶龙接上了，新收录图鉴 #{observation.asset.id:04d}。"
        return "奶龙接上了。"
    return "奶蛙接上了。"


def parse_chain_weights(value: str) -> tuple[int, ...]:
    try:
        weights = tuple(int(item.strip()) for item in value.split(","))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "chain weights must be integers: similar,weird,random"
        ) from exc
    if len(weights) != 3 or any(weight < 0 for weight in weights) or not any(weights):
        raise argparse.ArgumentTypeError(
            "chain weights require three nonnegative values with a positive total"
        )
    return weights


__all__ = [
    "COLLOQUIAL_COMMAND_ALIASES",
    "COMMAND_INTENTS",
    "COMMAND_LABELS",
    "CORRECTION_PATTERN",
    "DEFAULT_ANNUAL_BROADCAST_DAY",
    "DEFAULT_ANNUAL_BROADCAST_MONTH",
    "DEFAULT_ANNUAL_BROADCAST_TIME",
    "DISPLAY_LABELS",
    "DOUYIN_TOPIC_PATTERN",
    "GUESS_ANSWER_LABELS",
    "GUESS_ANSWER_PATTERN",
    "OTHER_MILKY_REACTIONS",
    "OTHER_MILKY_THRESHOLD",
    "OTHER_REACTIONS",
    "ZERO_ARG_MILK_TEXT_SAMPLES",
    "ZERO_ARG_SPEECH_SAMPLES",
    "_normalize_command_intent",
    "_strip_mention_tokens",
    "format_catalog_caption",
    "format_chain_caption",
    "format_concentration",
    "format_daily_stats",
    "format_existing_observation",
    "format_fortune_collection",
    "format_guess_already_settled",
    "format_guess_correct",
    "format_guess_no_assets",
    "format_guess_no_open_round",
    "format_guess_prompt",
    "format_guess_ranking",
    "format_guess_reveal",
    "format_guess_wrong",
    "format_hunter_ranking",
    "format_mention_reply",
    "format_milk_family_check",
    "format_milk_fortune",
    "format_milk_kinship_speech",
    "format_milk_name_for_other",
    "format_milk_name_grant",
    "format_milk_name_speech",
    "format_milk_name_welcome",
    "format_milk_name_welcome_speech",
    "format_prediction",
    "format_rarity",
    "has_direct_image",
    "is_catalog_command",
    "is_daily_stats_command",
    "is_guess_ranking_command",
    "is_guess_reveal_command",
    "is_guess_start_command",
    "is_hdr_milk_command",
    "is_help_command",
    "is_help_request",
    "is_hunter_ranking_command",
    "is_milk_fortune_command",
    "is_milk_name_command",
    "is_milk_name_grant_for_other_command",
    "is_milky_other",
    "is_random_milk_command",
    "make_milk_name",
    "media_response_mode",
    "mentioned_user_ids",
    "milk_concentration",
    "milk_name_options",
    "milk_nickname_variants",
    "normalize_colloquial_command",
    "other_reaction",
    "parse_asset_ids",
    "parse_chain_weights",
    "parse_correction_card_action",
    "parse_correction_command",
    "parse_custom_milk_name_command",
    "parse_daily_report_time",
    "parse_douyin_search_keywords",
    "parse_douyin_topic_request",
    "parse_fortune_collection_command",
    "parse_free_kinship_command",
    "parse_guess_answer",
    "parse_help_section",
    "parse_milk_avatar_command",
    "parse_milk_brawl_command",
    "parse_milk_family_album_command",
    "parse_nainiang_speech_command",
    "parse_naiwa_speech_command",
    "parse_silhouette_command",
    "parse_speech_command",
    "quote_attribution",
    "quote_source_label",
    "should_broadcast_annual_report",
    "should_reply_media_error",
    "suggest_command",
]
