"""群聊「入典」名场面生成器：指令解析与奶龙/奶蛙锐评语料。"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from typing import Literal

HallOfFameAction = Literal["enshrine", "random", "board"]


@dataclass(frozen=True)
class HallOfFameRequest:
    action: HallOfFameAction
    inline_quote: str = ""


HALL_OF_FAME_ROASTS: tuple[str, ...] = (
    "奶龙评语：这句话含抽象量超标，建议直接装裱挂在食堂正中央。",
    "奶蛙评语：哦齁齁齁！这句我能蹲荷叶上笑到明年开春呱！",
    "奶龙评语：已永久刻入本群石碑，日后绝不允许当事人装作没说过。",
    "奶蛙评语：西格玛奶蛙斜眼认证——年度群聊名场面预定呱。",
    "奶龙评语：听完这句，我手里的鸡腿都差点惊掉在地上。",
    "奶龙评语：小七已开启永久只读备份，撤回键在这儿不管用啦。",
    "奶蛙评语：呱，这发言比池塘里的涟漪还让人回味无穷。",
    "奶龙评语：如此直击灵魂的金句，不入典简直对不起全群围观群众。",
    "奶龙评语：本龙拍着大肚肚担保，半年后翻出来照样能把大家笑翻。",
    "奶蛙评语：群史馆馆长奶蛙已盖章，编号永久保留呱！",
    "奶龙评语：暴暴龙看完都甘拜下风，直呼群里卧虎藏龙。",
    "奶龙评语：建议写入年底群聊年度报告封面，排面直接拉满。",
    "奶蛙评语：刚才还在潜水，看见这句忍不住探头呱了一声好！",
    "奶龙评语：奶家族 108 位成员全票通过，正式批准入驻典中典！",
    "奶龙评语：这句的杀伤力约等于三根热乎鸡腿同时命中笑点。",
    "奶蛙评语：荷叶都在跟着抖，看来今天全群最佳金句稳了呱。",
    "奶龙评语：先记小本本上，以后斗嘴没词了直接拿这张海报镇场。",
    "奶龙评语：语言艺术的巅峰，建议当事人现场再朗诵一遍。",
    "奶蛙评语：已纳入荷塘非物质文化遗产，供后世奶家人瞻仰呱。",
    "奶龙评语：好家伙，一句话把全群含奶量直接顶破了表！",
)


def pick_hall_of_fame_roast() -> str:
    return secrets.choice(HALL_OF_FAME_ROASTS)


def parse_hall_of_fame_command(text: str) -> HallOfFameRequest | None:
    stripped = text.strip()
    if stripped in {"随机入典", "群聊黑历史", "黑历史", "名场面", "随机名场面", "典中典"}:
        return HallOfFameRequest(action="random")
    if stripped in {"入典榜", "黑历史榜", "入典列表", "名场面榜", "典中典榜"}:
        return HallOfFameRequest(action="board")
    if stripped in {"入典", "记小本本", "加入典中典", "收录名场面", "入典一下"}:
        return HallOfFameRequest(action="enshrine")
    match = re.fullmatch(
        r"(?:入典|记小本本|加入典中典)(?:[\s：:]+|(?=@))(.+)",
        stripped,
        flags=re.DOTALL,
    )
    if match:
        return HallOfFameRequest(action="enshrine", inline_quote=match.group(1).strip())
    return None
