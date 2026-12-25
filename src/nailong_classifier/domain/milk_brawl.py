"""奶家族大乱斗：角色技能、3 回合战报与鸡腿结算引擎。"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from .milk_family import FAMILY_CHARACTERS, family_character_rarity, family_character_series


@dataclass(frozen=True)
class CharacterSkill:
    name: str
    effect: str
    kind: str  # "burst" | "dodge" | "heal" | "reflect" | "crit" | "drain"


# 热门/特色角色专属抽象技能；其余角色按所属系列自动匹配风味技能。
CHARACTER_SKILLS: dict[str, CharacterSkill] = {
    "奶蛙": CharacterSkill("零帧捧腹大笑", "笑声震得对手脚底打滑", "burst"),
    "西格玛奶蛙": CharacterSkill("高清斜眼硬控", "无视防御直接穿透对手心理防线", "crit"),
    "小奶蛙": CharacterSkill("荷叶连环跳", "身法灵动轻松闪开一击并反踢", "dodge"),
    "奶蛋": CharacterSkill("圆润滚筒撞击", "滚成一团撞得对手措手不及", "burst"),
    "奶粉": CharacterSkill("限定柔光护盾", "软萌气场让对手不忍心下重手并回血", "heal"),
    "奶屎": CharacterSkill("抽象精神攻击", "画风过于清奇直接让对手愣住两秒", "crit"),
    "奶茶": CharacterSkill("全糖去冰续命", "吨吨灌下一口能量瞬间回血", "heal"),
    "奶猫": CharacterSkill("高冷无视闪避", "假装没看见攻击顺手挠了一下", "dodge"),
    "奶狗": CharacterSkill("热情摇尾扑击", "连环贴贴把对手撞得七荤八素", "burst"),
    "奶章鱼": CharacterSkill("八脚同时拍砖", "多线程输出打出密集连击", "burst"),
    "奶龟": CharacterSkill("硬壳缩头反弹", "缩进壳里硬吃伤害并反震对手", "reflect"),
    "奶蘑菇": CharacterSkill("雨伞孢子迷雾", "撑起伞盖挡住攻击顺便回血", "heal"),
    "奶圣诞树": CharacterSkill("彩灯闪光暴击", "全树彩灯齐闪把对手晃到睁不开眼", "crit"),
    "奶水豚": CharacterSkill("顶橘子佛系禅定", "情绪稳如泰山免疫惊吓并回血", "heal"),
    "奶熊猫": CharacterSkill("熬夜黑眼圈凝视", "国宝威压顺手吸走对手精神值", "drain"),
    "奶柴犬": CharacterSkill("咧嘴治愈反杀", "笑得人畜无害却暗中憋出暴击", "crit"),
    "奶柯基": CharacterSkill("小短腿涡轮冲刺", "底盘极低灵活闪避后反手撞击", "dodge"),
    "奶仓鼠": CharacterSkill("腮帮表情包连发", "一口气吐出十张神图砸晕对手", "burst"),
    "奶海豹": CharacterSkill("啪啪鼓掌嘲讽", "躺平摆烂顺手反弹对手火力", "reflect"),
    "奶刺猬": CharacterSkill("圆球扎手反甲", "缩成一团让对手打人先扎自己", "reflect"),
    "奶鲸鱼": CharacterSkill("深海鲸喜水柱", "头顶喷出高压水花席卷全场", "burst"),
    "奶猫头鹰": CharacterSkill("深夜突袭盯梢", "越夜越精神精准命中要害", "crit"),
    "奶恐龙": CharacterSkill("异星大肚肚弹射", "duang 的一下把对手弹飞三米远", "burst"),
    "奶鸡腿": CharacterSkill("防盗警报反咬", "触发奶龙护食警报反手狠咬一口", "reflect"),
    "奶布丁": CharacterSkill("Q弹晃动卸力", "抖三抖弹开大半伤害并反震", "reflect"),
    "奶泡芙": CharacterSkill("奶油爆浆暴击", "炸出满屏奶油把对手糊成白脸", "crit"),
    "奶露营灯": CharacterSkill(
        "1500流明战术爆闪",
        "拉开93cm伸缩杆720°强光致盲并祭出闲鱼300元精神暴击",
        "burst",
    ),
    "奶平安果": CharacterSkill(
        "赛博平安果暴击",
        "甩出满屏红彤彤糖霜苹果雨砸晕对手并附带圣诞平安暴击",
        "crit",
    ),
    "奶可颂": CharacterSkill("酥皮风暴连斩", "掉了一地酥皮渣滑倒对手", "burst"),
    "奶包子": CharacterSkill("热气蒸笼回血", "刚出笼热乎乎的直接恢复体力", "heal"),
    "奶吐司": CharacterSkill("方正格挡反击", "用厚实烤边稳稳架住攻击", "reflect"),
    "奶汉堡": CharacterSkill("双层加料重压", "分量十足直接把对手压在原地", "burst"),
    "奶荷包蛋": CharacterSkill("溏心闪光致盲", "蛋黄反光晃花对手视线趁机抢攻", "dodge"),
    "奶西瓜": CharacterSkill("冰镇吃瓜回血", "掏出冰瓜啃两口顺便回满状态", "heal"),
    "奶草莓": CharacterSkill("幸运小甜暴击", "甜度爆表打出意想不到的高伤", "crit"),
    "奶仙人掌": CharacterSkill("佛系带刺反伤", "原地不动照样把对手扎得直跳", "reflect"),
    "奶云朵": CharacterSkill("飘逸云端闪避", "飘到半空让对手挥了个寂寞", "dodge"),
    "奶幽灵": CharacterSkill("半夜隐身偷袭", "原地透明躲过攻击再背后吓人", "dodge"),
    "奶雪人": CharacterSkill("围巾寒冰减速", "丢出一团雪球冻住对手节奏", "drain"),
    "奶宇航员": CharacterSkill("太空失重重拳", "脱离地心引力从天而降暴击", "crit"),
    "奶星星": CharacterSkill("许愿星光满格", "召唤幸运流星狠砸对手脑门", "crit"),
    "奶鸭": CharacterSkill("嘎嘎魔音穿脑", "摇摆走位外加连环嘎声干扰", "burst"),
    "奶鹅": CharacterSkill("池塘霸主拧人", "昂首阔步直接把对手追着满场跑", "crit"),
    "奶牛": CharacterSkill("纯正鲜奶补给", "喝口自家纯奶原地恢复元气", "heal"),
    "奶虎": CharacterSkill("纸老虎真猛扑", "虚晃一枪后突然暴起一击", "burst"),
    "奶狮": CharacterSkill("午睡起床气吼", "被吵醒后发出震天暴击咆哮", "crit"),
    "奶猴": CharacterSkill("上蹿下跳偷桃", "闪转腾挪偷走对手一点体力", "drain"),
    "奶独角兽": CharacterSkill("彩虹螺旋冲锋", "顶着祥瑞光环打出绚丽暴击", "crit"),
    "奶火锅": CharacterSkill("红油翻滚暴击", "舀起一勺滚烫牛油汤香气控场", "burst"),
    "奶烧烤": CharacterSkill("孜然撒粉盲打", "漫天孜然香气让对手当场流口水", "drain"),
    "奶咖啡": CharacterSkill("双倍浓缩过载", "早八续命BUFF拉满连打两拳", "burst"),
    "奶泡面": CharacterSkill("三分钟泡发回血", "掀开面盖热气腾腾恢复元气", "heal"),
    "奶彩虹": CharacterSkill("七彩锦鲤护体", "莫名其妙闪避一切厄运并回血", "heal"),
    "奶闪电": CharacterSkill("零延迟秒回劈击", "抢在对手抬手前完成精准打击", "crit"),
    "奶机器人": CharacterSkill("冷笑话死机射线", "一本正经讲冷笑话冻住对手CPU", "drain"),
    "奶外星人": CharacterSkill("飞碟引力吸腿", "用未知星际科技顺走对手鸡腿", "drain"),
    "奶魔法师": CharacterSkill("需求消失咒语", "挥舞魔杖把对手攻击变成空气", "dodge"),
    "奶忍者": CharacterSkill("已读不回替身术", "留下一块木头瞬间闪到背后反击", "dodge"),
    "奶程序员": CharacterSkill("能跑别动结界", "祭出祖传注释代码反弹所有改动", "reflect"),
    "奶海獭": CharacterSkill("牵手贴贴护盾", "紧紧抱住贝壳与奶亲合力回血", "heal"),
    "奶河豚": CharacterSkill("气鼓鼓反伤球", "原地膨胀成圆球把对手弹飞", "reflect"),
    "奶羊驼": CharacterSkill("慈祥抽象吐口水", "精准命中对手脑门造成精神暴击", "crit"),
}

_SERIES_DEFAULT_SKILLS: dict[str, CharacterSkill] = {
    "萌兽动物系": CharacterSkill("奶兽圆肚冲撞", "挺起圆滚滚的肚皮向前一顶", "burst"),
    "美食甜品系": CharacterSkill("香气诱惑偷袭", "趁对手咽口水时抢先出手", "drain"),
    "经典奇遇系": CharacterSkill("奶气奇遇波动", "释放莫名其妙但很管用的抽象冲击", "crit"),
}

_TWIST_LINES = (
    "场外奶龙闻着鸡腿味路过，差点把裁判碗端走",
    "围观奶蛙在荷叶上笑得直拍大腿，给气氛加了十成",
    "小七举着计分牌宣布：这波操作完全不符合牛顿定律",
    "暴暴龙在观众席冷哼一声，偷偷记下了这招",
    "全群奶家族齐声呐喊，含奶量直接拉到天花板",
)


def skill_for_character(character: str) -> CharacterSkill:
    if character in CHARACTER_SKILLS:
        return CHARACTER_SKILLS[character]
    return _SERIES_DEFAULT_SKILLS.get(
        family_character_series(character),
        _SERIES_DEFAULT_SKILLS["经典奇遇系"],
    )


@dataclass(frozen=True)
class BrawlFighter:
    user_id: str
    display_name: str
    character: str
    rarity_label: str
    skill: CharacterSkill
    max_hp: int
    atk: int
    end_hp: int


@dataclass(frozen=True)
class BrawlResult:
    left: BrawlFighter
    right: BrawlFighter
    winner_side: str  # "left" | "right"
    rounds: tuple[str, ...]
    twist: str
    drumstick_reward: int

    @property
    def winner(self) -> BrawlFighter:
        return self.left if self.winner_side == "left" else self.right

    @property
    def loser(self) -> BrawlFighter:
        return self.right if self.winner_side == "left" else self.left


def _fighter_stats(character: str, fortune_score: int) -> tuple[int, int]:
    rarity_code, _ = family_character_rarity(character)
    rarity_hp = {"easter_egg": 14, "hidden": 12, "rare": 6, "common": 0}.get(rarity_code, 0)
    rarity_atk = {"easter_egg": 4, "hidden": 3, "rare": 2, "common": 0}.get(rarity_code, 0)
    clamped = max(0, min(100, fortune_score))
    max_hp = 100 + rarity_hp + clamped // 5
    atk = 18 + rarity_atk + clamped // 12
    return max_hp, atk


def run_milk_brawl(
    *,
    left_id: str,
    left_name: str,
    left_character: str,
    left_fortune_score: int = 50,
    right_id: str,
    right_name: str,
    right_character: str,
    right_fortune_score: int = 50,
) -> BrawlResult:
    """运行一场 3 回合的奶家族大乱斗，保证节奏明快且必分胜负。"""
    if left_character not in FAMILY_CHARACTERS:
        left_character = secrets.choice(FAMILY_CHARACTERS)
    if right_character not in FAMILY_CHARACTERS:
        right_character = secrets.choice(FAMILY_CHARACTERS)

    l_max_hp, l_atk = _fighter_stats(left_character, left_fortune_score)
    r_max_hp, r_atk = _fighter_stats(right_character, right_fortune_score)
    l_hp, r_hp = l_max_hp, r_max_hp
    l_skill = skill_for_character(left_character)
    r_skill = skill_for_character(right_character)
    _, l_rarity = family_character_rarity(left_character)
    _, r_rarity = family_character_rarity(right_character)

    rounds: list[str] = []

    def perform_turn(
        round_no: int,
        att_name: str,
        att_char: str,
        att_skill: CharacterSkill,
        att_atk: int,
        att_hp: int,
        att_max: int,
        def_name: str,
        def_char: str,
        def_skill: CharacterSkill,
        def_hp: int,
    ) -> tuple[int, int, str]:
        base = att_atk + secrets.randbelow(13) - 3
        trigger = secrets.randbelow(100) < 42
        # 防守方闪避或反伤触发
        if def_skill.kind == "dodge" and secrets.randbelow(100) < 28:
            counter = max(6, base // 2)
            att_hp = max(0, att_hp - counter)
            return (
                att_hp,
                def_hp,
                (
                    f"第 {round_no} 回合：{def_name}的【{def_char}】触发「{def_skill.name}」"
                    f"丝滑闪避，反手回敬 {counter} 点伤害！"
                ),
            )
        if trigger:
            if att_skill.kind == "crit":
                dmg = int(base * 1.55)
                def_hp = max(0, def_hp - dmg)
                return (
                    att_hp,
                    def_hp,
                    (
                        f"第 {round_no} 回合：{att_name}的【{att_char}】发动「{att_skill.name}」，"
                        f"{att_skill.effect}，暴击 {dmg} 点！"
                    ),
                )
            if att_skill.kind == "burst":
                dmg = int(base * 1.38)
                def_hp = max(0, def_hp - dmg)
                return (
                    att_hp,
                    def_hp,
                    (
                        f"第 {round_no} 回合：{att_name}的【{att_char}】使出「{att_skill.name}」，"
                        f"{att_skill.effect}，造成 {dmg} 点伤害！"
                    ),
                )
            if att_skill.kind == "heal":
                dmg = max(10, int(base * 0.85))
                heal = 12 + secrets.randbelow(9)
                def_hp = max(0, def_hp - dmg)
                att_hp = min(att_max, att_hp + heal)
                return (
                    att_hp,
                    def_hp,
                    (
                        f"第 {round_no} 回合：{att_name}的【{att_char}】触发「{att_skill.name}」，"
                        f"回血 +{heal} 并顺手打出 {dmg} 点伤害！"
                    ),
                )
            if att_skill.kind == "drain":
                dmg = int(base * 1.15)
                heal = max(6, dmg // 3)
                def_hp = max(0, def_hp - dmg)
                att_hp = min(att_max, att_hp + heal)
                return (
                    att_hp,
                    def_hp,
                    (
                        f"第 {round_no} 回合：{att_name}的【{att_char}】使出「{att_skill.name}」，"
                        f"吸走 {dmg} 点血量并回复 +{heal}！"
                    ),
                )
        dmg = max(8, base)
        if def_skill.kind == "reflect" and secrets.randbelow(100) < 35:
            reflected = max(6, int(dmg * 0.4))
            def_hp = max(0, def_hp - max(6, dmg - reflected))
            att_hp = max(0, att_hp - reflected)
            return (
                att_hp,
                def_hp,
                (
                    f"第 {round_no} 回合：{att_name}的【{att_char}】猛攻，但被{def_name}的"
                    f"【{def_char}】「{def_skill.name}」反弹 {reflected} 点伤害！"
                ),
            )
        def_hp = max(0, def_hp - dmg)
        return (
            att_hp,
            def_hp,
            (
                f"第 {round_no} 回合：{att_name}的【{att_char}】挺起大肚肚撞向"
                f"【{def_char}】，造成 {dmg} 点伤害！"
            ),
        )

    left_first = secrets.randbelow(2) == 0
    for r_no in range(1, 4):
        if left_first:
            l_hp, r_hp, line1 = perform_turn(
                r_no, left_name, left_character, l_skill, l_atk, l_hp, l_max_hp,
                right_name, right_character, r_skill, r_hp,
            )
            rounds.append(line1)
            if r_hp <= 0 or l_hp <= 0:
                break
            r_hp, l_hp, line2 = perform_turn(
                r_no, right_name, right_character, r_skill, r_atk, r_hp, r_max_hp,
                left_name, left_character, l_skill, l_hp,
            )
            rounds.append(line2)
        else:
            r_hp, l_hp, line1 = perform_turn(
                r_no, right_name, right_character, r_skill, r_atk, r_hp, r_max_hp,
                left_name, left_character, l_skill, l_hp,
            )
            rounds.append(line1)
            if l_hp <= 0 or r_hp <= 0:
                break
            l_hp, r_hp, line2 = perform_turn(
                r_no, left_name, left_character, l_skill, l_atk, l_hp, l_max_hp,
                right_name, right_character, r_skill, r_hp,
            )
            rounds.append(line2)
        if l_hp <= 0 or r_hp <= 0:
            break

    if l_hp > r_hp:
        winner_side = "left"
    elif r_hp > l_hp:
        winner_side = "right"
    else:
        winner_side = "left" if secrets.randbelow(2) == 0 else "right"
        if winner_side == "left":
            r_hp = max(0, r_hp - 1)
        else:
            l_hp = max(0, l_hp - 1)
        rounds.append("加时抢鸡腿决胜：双方血量打平，最后拼手速抢到终极鸡腿险胜 1 点！")

    return BrawlResult(
        left=BrawlFighter(
            left_id, left_name, left_character, l_rarity, l_skill, l_max_hp, l_atk, l_hp,
        ),
        right=BrawlFighter(
            right_id, right_name, right_character, r_rarity, r_skill, r_max_hp, r_atk, r_hp,
        ),
        winner_side=winner_side,
        rounds=tuple(rounds),
        twist=secrets.choice(_TWIST_LINES),
        drumstick_reward=2,
    )
