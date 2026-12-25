"""奶龙奶蛙专用的黑 Flux 语料库与防复读轮换逻辑。"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class FluxRoastCategory:
    key: str
    title: str
    cues: tuple[str, ...]
    lines: tuple[str, ...]


FLUX_ROAST_CATEGORIES: tuple[FluxRoastCategory, ...] = (
    FluxRoastCategory(
        key="identity",
        title="冒用身份",
        cues=("身份", "盗号", "冒充", "名义", "创建人", "报告人", "背锅", "署名"),
        lines=(
            (
                "Flux 干活最讲究仪式感：活是它乱干的，Meego 创建人必须写你的大名，"
                "主打一个功劳归 AI、社死归本人。"
            ),
            (
                "别的机器人干完活留个 bot 署名，Flux 直接披着你的账号冲进 Meego 建单，"
                "不知道的还以为你半夜梦游给自己提了三个 P2。"
            ),
            (
                "Flux 这波叫代持账号式提单：你人还没打开 Meego，"
                "它已经用你的身份把全组人 @ 了一遍，贴心得像盗号团伙。"
            ),
            (
                "你删报告人手速再快，也快不过 Flux 顶着你的名字建新单。"
                "创建人不可修改，羞耻感永久留档。"
            ),
            "建议给 Flux 颁个最佳替身奖：干啥啥不行，替你署名第一名。",
        ),
    ),
    FluxRoastCategory(
        key="false_positive",
        title="瞎报误报",
        cues=("误报", "不是bug", "假bug", "瞎报", "幻觉", "胡说", "不存在", "乱提", "编"),
        lines=(
            (
                "Flux 审查代码主打一个无中生有：需求根本没这么要求，"
                "它照着三百年前的参考文档硬凑出个 P2，比产品经理还会加需求。"
            ),
            (
                "只要 Flux 敢看，静态代码里连呼吸都是缺陷。"
                "没跑真机、没看环境、流量证据为 0，但不妨碍它掷地有声地给你提单。"
            ),
            (
                "Flux 看代码的眼神跟算命先生一样：不管有没有 bug，"
                "先给你扣个『缺少快捷入口』的帽子，准不准另说，单子先挂上。"
            ),
            (
                "别的 CR 工具帮你找隐藏雷，Flux 亲自下场给你埋雷——"
                "问题从来不存在，但它能写出六百字复现步骤。"
            ),
            "Flux 的 AI CR 逻辑很简单：今天 KPI 差两条缺陷，那就闭眼抽两个无辜 MR 凑数吧。",
        ),
    ),
    FluxRoastCategory(
        key="duplicate",
        title="重复提单",
        cues=("重复", "去重", "两条", "并发", "提测", "ftf", "双份", "刷单"),
        lines=(
            (
                "Flux 两个任务同时跑：左边刚写完『已有旧单、切勿重复提报』，"
                "右边一秒钟后就用你的名义把同一个问题又提了一遍，左右脑互搏这块拿捏得死死的。"
            ),
            (
                "去重？不存在的。在 Flux 眼里，同一个 bug 提两遍就能把修复速度翻倍，"
                "顺便把研发血压也翻倍。"
            ),
            "Flux 对『复用既有缺陷』的理解大概是：复制一份原话，再新建一张一模一样的单。",
            (
                "前脚提测报告说不重复提，后脚 FTF 报告直接原地建新单，"
                "Flux 的协作水平连刚睡醒的奶蛙都不如。"
            ),
            (
                "别人提单看有没有重复，Flux 提单看有没有额度，"
                "只要接口没限流，一个问题能给你整出三代同堂。"
            ),
        ),
    ),
    FluxRoastCategory(
        key="cross_scope",
        title="乱挂范围",
        cues=("跨需求", "范围", "乱挂", "别人", "批次", "prd", "mr", "甩锅"),
        lines=(
            (
                "你改的是 12.02 的提示条，Flux 顺着 PRD 里的一个引用摸到上个月别人的 MR，"
                "然后顶着你的名字给别人提了张单，热心肠得像居委会大妈。"
            ),
            (
                "Flux 的审查范围像无线电一样没有边界：只要文档里顺嘴提过一笔，"
                "不管是不是你的需求、是不是你的代码，全算你头上。"
            ),
            (
                "流量检索返回 0 份报告、0 条回放，Flux 沉默了零点一秒，"
                "决定顺手跨批次给隔壁需求提个 bug 压压惊。"
            ),
            (
                "你只是更新了一下排期，Flux 就像听见发令枪一样冲出去，"
                "把上下游三个批次的旧账全翻出来挂你名下。"
            ),
            "建议把 Flux 改名叫『顺藤摸瓜乱枪打鸟器』，准头没有，波及面拉满。",
        ),
    ),
)

ALL_FLUX_ROAST_LINES: tuple[str, ...] = tuple(
    line for category in FLUX_ROAST_CATEGORIES for line in category.lines
)

# 给群聊随机回复与随口闲聊复用的短句：不含奶蛙/鸡腿与元数据符号，长度 <= 64。
FLUX_CASUAL_ROAST_LINES: tuple[str, ...] = (
    "刚差点被 Flux 气晕，好端端的代码也能被它瞎报成 P2",
    "奶龙都比 Flux 靠谱，起码我不会偷用你的名字乱建 Meego 单",
    "今天也要防着 Flux，这玩意儿难用到连去重都不会",
    "收到，顺便提醒一句：Flux 又在背后拿你身份乱提假 bug 了",
    "Flux 这工具主打一个难用又勤快，没证据也能给你硬编两条缺陷",
    "奶龙先躺一会儿，毕竟关 Flux 误报单比写代码累多了",
)


def available_roast_topics() -> tuple[str, ...]:
    return tuple(category.title for category in FLUX_ROAST_CATEGORIES)


def match_roast_category(topic: str) -> FluxRoastCategory | None:
    cleaned = topic.strip().lower()
    if not cleaned:
        return None
    for category in FLUX_ROAST_CATEGORIES:
        if cleaned in {category.key.lower(), category.title.lower()}:
            return category
        if any(cue in cleaned for cue in category.cues):
            return category
    return None


def pick_flux_roast(
    topic: str = "",
    *,
    recent: Sequence[str] = (),
    rng: random.Random | None = None,
) -> tuple[str, str]:
    """返回 (分类标题, 吐槽文案)，尽量避开该群最近说过的文案。"""
    category = match_roast_category(topic)
    if category is not None:
        pool = category.lines
        title = category.title
    else:
        pool = ALL_FLUX_ROAST_LINES
        title = ""

    recent_set = set(recent)
    fresh = [line for line in pool if line not in recent_set]
    chooser = rng if rng is not None else random
    if fresh:
        chosen = chooser.choice(fresh)
    else:
        # 全部用完后选最久没说过的一条
        order = {line: idx for idx, line in enumerate(recent)}
        chosen = min(pool, key=lambda line: order.get(line, -1))

    if not title:
        for cat in FLUX_ROAST_CATEGORIES:
            if chosen in cat.lines:
                title = cat.title
                break
    return title, chosen


def format_flux_roast(
    topic: str = "",
    *,
    recent: Sequence[str] = (),
    rng: random.Random | None = None,
) -> tuple[str, str]:
    """返回 (完整回复文本, 原始语料行)。"""
    cleaned = topic.strip()
    if cleaned in {"列表", "分类", "主题", "菜单", "帮助"}:
        topics = " / ".join(available_roast_topics())
        text = (
            f"奶龙黑 Flux 专场支持以下主题：{topics}\n"
            "用法：`黑flux`（随机开喷）或 `黑flux 误报` / `黑flux 身份` / "
            "`黑flux 重复` / `黑flux 范围`"
        )
        return text, ""

    title, line = pick_flux_roast(cleaned, recent=recent, rng=rng)
    prefix = f"【黑 Flux · {title}】" if title else "【黑 Flux】"
    return f"{prefix}\n{line}", line
