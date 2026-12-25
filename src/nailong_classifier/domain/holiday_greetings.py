from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta


@dataclass(frozen=True)
class HolidayGreeting:
    key: str  # e.g. "2026-winter-solstice"
    slug: str
    name: str
    holiday_date: date
    send_time: time
    text: str


# 固定公历节日：(month, day, slug, name, send_time, text)
_SOLAR_HOLIDAYS: tuple[tuple[int, int, str, str, time, str], ...] = (
    (
        1,
        1,
        "new-year",
        "元旦",
        time(10, 0),
        "新的一年也要按时吃鸡腿，少写一点 bug，多摸一点鱼～\n\n元旦快乐！爱你奶家人",
    ),
    (
        2,
        14,
        "valentines",
        "情人节",
        time(13, 14),
        "没对象没关系，至少本龙和奶蛙每天都在群里陪你～\n\n情人节快乐！爱你奶家人",
    ),
    (
        4,
        1,
        "april-fools",
        "愚人节",
        time(11, 0),
        (
            "宣布一个消息：今天起所有需求自动延后两周，鸡腿补贴涨到 100%（骗你的）"
            "\n\n愚人节快乐！爱你奶家人"
        ),
    ),
    (
        5,
        1,
        "labor-day",
        "劳动节",
        time(10, 0),
        "打工辛苦啦，今天谁也不许提工作，只许躺平炫饭～\n\n劳动节快乐！爱你奶家人",
    ),
    (
        6,
        1,
        "childrens-day",
        "儿童节",
        time(10, 0),
        "不管几岁，开心万岁，今天人人都是三岁小奶龙～\n\n儿童节快乐！爱你奶家人",
    ),
    (
        10,
        1,
        "national-day",
        "国庆节",
        time(10, 0),
        "山河锦绣，假期快乐，愿你出门不堵车、回程不调休～\n\n国庆节快乐！爱你奶家人",
    ),
    (
        10,
        31,
        "halloween",
        "万圣节",
        time(17, 30),
        "不给鸡腿就捣蛋！今晚谁敢不发奶图，本龙就去你梦里啃键盘～\n\n万圣节快乐！爱你奶家人",
    ),
    (
        11,
        11,
        "singles-day",
        "双十一",
        time(11, 11),
        "购物车清空了吗？钱包瘪了没关系，至少群里还有免费的奶币～\n\n双十一快乐！爱你奶家人",
    ),
    (
        12,
        24,
        "christmas-eve",
        "平安夜",
        time(17, 0),
        "平安夜的苹果要咬得脆脆的，烦恼统统打包扔进漂流瓶～\n\n平安夜快乐！爱你奶家人",
    ),
    (
        12,
        25,
        "christmas",
        "圣诞节",
        time(10, 0),
        "Jingle bells～圣诞老人爬烟囱太累了，今年换本龙扛着鸡腿来派礼物！\n\n圣诞快乐！爱你奶家人",
    ),
    (
        12,
        31,
        "new-years-eve",
        "跨年夜",
        time(18, 0),
        "这一年辛苦啦，所有没实现的愿望和没吃够的鸡腿，统统留到明年翻倍兑现～\n\n跨年快乐！爱你奶家人",
    ),
)

# 农历及节气节日文案与发送时间
_MOVABLE_META: dict[str, tuple[str, time, str]] = {
    "spring-eve": (
        "除夕",
        time(17, 0),
        "烟火向星辰，所愿皆成真，今晚饺子鸡腿管够，明年继续一起奶！\n\n除夕快乐！爱你奶家人",
    ),
    "spring-festival": (
        "春节",
        time(10, 0),
        "恭喜发财，红包拿来！新岁顺遂无忧，奶力全年满格暴走～\n\n新年快乐！爱你奶家人",
    ),
    "lantern-festival": (
        "元宵节",
        time(17, 0),
        "天上月圆，碗里汤圆，今天吃甜的咸的都算奶家认证好胃口～\n\n元宵节快乐！爱你奶家人",
    ),
    "qingming": (
        "清明",
        time(10, 0),
        "清明时节雨纷纷，记得趁春光出去透透气，把坏心情都晒干～\n\n清明安康！爱你奶家人",
    ),
    "dragon-boat": (
        "端午节",
        time(10, 0),
        "甜粽咸粽别吵了，配个大鸡腿都好吃！愿你一举高“粽”～\n\n端午安康！爱你奶家人",
    ),
    "qixi": (
        "七夕",
        time(17, 0),
        "银河鹊桥搭好了，今天群里免费发奶亲祝福，愿有情人终成奶家人～\n\n七夕快乐！爱你奶家人",
    ),
    "mid-autumn": (
        "中秋节",
        time(17, 0),
        "但愿人长久，千里共炫月饼！今晚记得抬头看看月亮，顺便摸一把奶龙～\n\n中秋快乐！爱你奶家人",
    ),
    "winter-solstice": (
        "冬至",
        time(17, 0),
        "差不多冬至一早一晚还是有雨\n当初的坚持现已令你很怀疑～\n\n冬至快乐！爱你奶家人",
    ),
}

# 2026–2030 农历/节气精确公历日期表
_MOVABLE_DATES: dict[int, dict[str, tuple[int, int]]] = {
    2026: {
        "spring-eve": (2, 16),
        "spring-festival": (2, 17),
        "lantern-festival": (3, 3),
        "qingming": (4, 5),
        "dragon-boat": (6, 19),
        "qixi": (8, 19),
        "mid-autumn": (9, 25),
        "winter-solstice": (12, 22),
    },
    2027: {
        "spring-eve": (2, 5),
        "spring-festival": (2, 6),
        "lantern-festival": (2, 20),
        "qingming": (4, 5),
        "dragon-boat": (6, 9),
        "qixi": (8, 8),
        "mid-autumn": (9, 15),
        "winter-solstice": (12, 22),
    },
    2028: {
        "spring-eve": (1, 25),
        "spring-festival": (1, 26),
        "lantern-festival": (2, 9),
        "qingming": (4, 4),
        "dragon-boat": (5, 28),
        "qixi": (8, 26),
        "mid-autumn": (10, 3),
        "winter-solstice": (12, 21),
    },
    2029: {
        "spring-eve": (2, 12),
        "spring-festival": (2, 13),
        "lantern-festival": (2, 27),
        "qingming": (4, 4),
        "dragon-boat": (6, 16),
        "qixi": (8, 16),
        "mid-autumn": (9, 22),
        "winter-solstice": (12, 21),
    },
    2030: {
        "spring-eve": (2, 2),
        "spring-festival": (2, 3),
        "lantern-festival": (2, 17),
        "qingming": (4, 5),
        "dragon-boat": (6, 5),
        "qixi": (8, 5),
        "mid-autumn": (9, 12),
        "winter-solstice": (12, 22),
    },
}

# 允许在预定发送时间之后最多补发 2 小时，避免凌晨重启误触发前一天节日。
SEND_WINDOW = timedelta(hours=2)


def holidays_for_year(year: int) -> list[HolidayGreeting]:
    """返回指定年份的全部公历与农历节日祝福（按日期排序）。"""
    items: list[HolidayGreeting] = []
    for month, day, slug, name, send_time, text in _SOLAR_HOLIDAYS:
        items.append(
            HolidayGreeting(
                key=f"{year}-{slug}",
                slug=slug,
                name=name,
                holiday_date=date(year, month, day),
                send_time=send_time,
                text=text,
            )
        )
    for slug, (month, day) in _MOVABLE_DATES.get(year, {}).items():
        name, send_time, text = _MOVABLE_META[slug]
        items.append(
            HolidayGreeting(
                key=f"{year}-{slug}",
                slug=slug,
                name=name,
                holiday_date=date(year, month, day),
                send_time=send_time,
                text=text,
            )
        )
    items.sort(key=lambda item: (item.holiday_date, item.send_time, item.slug))
    return items


def due_holiday_greetings(now: datetime) -> list[HolidayGreeting]:
    """返回当前时刻处于发送窗口内的节日祝福列表。"""
    today = now.date()
    due: list[HolidayGreeting] = []
    for item in holidays_for_year(today.year):
        if item.holiday_date != today:
            continue
        start_dt = datetime.combine(today, item.send_time, tzinfo=now.tzinfo)
        if start_dt <= now <= start_dt + SEND_WINDOW:
            due.append(item)
    return due


def upcoming_holiday_greetings(today: date, *, limit: int = 5) -> list[HolidayGreeting]:
    """返回今天及之后最近的若干节日。"""
    pool = holidays_for_year(today.year) + holidays_for_year(today.year + 1)
    future = [item for item in pool if item.holiday_date >= today]
    return future[: max(1, limit)]
