"""年度报告 SQLite 统计聚合查询（同时供 BotStore 与 Web GalleryRepository 复用）。"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..domain.annual_report import (
    GroupAnnualReport,
    HighlightAsset,
    PairRankingEntry,
    PartnerSummary,
    PersonalAnnualReport,
    RankingEntry,
    derive_group_persona,
    derive_personal_persona,
)

LOCAL_TIMEZONE = ZoneInfo("Asia/Shanghai")


def _year_bounds(year: int) -> tuple[str, str, str, str]:
    day_start = f"{year:04d}-01-01"
    day_end = f"{year:04d}-12-31"
    ts_start = f"{year:04d}-01-01"
    ts_next = f"{year + 1:04d}-01-01"
    return day_start, day_end, ts_start, ts_next


def _parse_local_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=LOCAL_TIMEZONE)
    return parsed.astimezone(LOCAL_TIMEZONE)


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def _resolve_user_name(
    conn: sqlite3.Connection,
    user_hash: str,
    fallback: str | None = None,
) -> tuple[str, str | None, str | None]:
    """返回 (展示名, 奶名, first_seen_at)。"""
    milk_name: str | None = None
    display_name: str | None = None
    first_seen_at: str | None = None

    if _table_exists(conn, "milk_names"):
        row = conn.execute(
            "SELECT milk_name, original_name FROM milk_names WHERE user_hash = ?",
            (user_hash,),
        ).fetchone()
        if row:
            milk_name = row["milk_name"] or None
            display_name = row["original_name"] or None

    if _table_exists(conn, "milk_family_members"):
        row = conn.execute(
            "SELECT display_name, first_seen_at FROM milk_family_members WHERE user_hash = ?",
            (user_hash,),
        ).fetchone()
        if row:
            if not display_name and row["display_name"]:
                display_name = row["display_name"]
            first_seen_at = row["first_seen_at"]

    resolved = milk_name or display_name or fallback or "神秘奶友"
    return resolved, milk_name, first_seen_at


def _resolve_names_batch(conn: sqlite3.Connection, hashes: set[str]) -> dict[str, str]:
    if not hashes:
        return {}
    names: dict[str, str] = {}
    placeholders = ",".join("?" for _ in hashes)
    params = tuple(hashes)
    if _table_exists(conn, "milk_names"):
        for row in conn.execute(
            f"SELECT user_hash, milk_name, original_name FROM milk_names WHERE user_hash IN ({placeholders})",
            params,
        ).fetchall():
            names[row["user_hash"]] = row["milk_name"] or row["original_name"] or "神秘奶友"
    if _table_exists(conn, "milk_family_members"):
        for row in conn.execute(
            f"SELECT user_hash, display_name FROM milk_family_members WHERE user_hash IN ({placeholders})",
            params,
        ).fetchall():
            if row["user_hash"] not in names and row["display_name"]:
                names[row["user_hash"]] = row["display_name"]
    return names


def _to_highlight_asset(row: sqlite3.Row | None) -> HighlightAsset | None:
    if row is None:
        return None
    return HighlightAsset(
        asset_id=int(row["id"]),
        label=str(row["label"]),
        seen_count=int(row["seen_count"]),
        file_name=str(row["file_name"]),
        description=row["description"],
        discoverer_name=row["discoverer_name"],
    )


def build_personal_annual_report(
    conn: sqlite3.Connection,
    *,
    year: int,
    user_hash: str,
    chat_hash: str | None = None,
    fallback_name: str | None = None,
    today: date | None = None,
) -> PersonalAnnualReport:
    """聚合生成个人年度报告。chat_hash 不为空时优先统计该群内数据，图鉴首发按个人全站统计。"""
    day_start, day_end, ts_start, ts_next = _year_bounds(year)
    display_name, milk_name, first_seen_at = _resolve_user_name(
        conn, user_hash, fallback=fallback_name
    )

    ref_today = today or datetime.now(LOCAL_TIMEZONE).date()
    first_dt = _parse_local_datetime(first_seen_at)
    if first_dt is not None:
        companion_days = max(1, (ref_today - first_dt.date()).days + 1)
    else:
        companion_days = 1

    # 1. 奶亲关系
    inviter_name: str | None = None
    invited_count = 0
    if _table_exists(conn, "milk_kinships"):
        if chat_hash:
            inv_row = conn.execute(
                "SELECT inviter_hash FROM milk_kinships WHERE chat_hash = ? AND newcomer_hash = ?",
                (chat_hash, user_hash),
            ).fetchone()
            cnt_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM milk_kinships
                WHERE chat_hash = ? AND inviter_hash = ?
                  AND created_at >= ? AND created_at < ?
                """,
                (chat_hash, user_hash, ts_start, ts_next),
            ).fetchone()
        else:
            inv_row = conn.execute(
                "SELECT inviter_hash FROM milk_kinships WHERE newcomer_hash = ? ORDER BY created_at ASC LIMIT 1",
                (user_hash,),
            ).fetchone()
            cnt_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM milk_kinships
                WHERE inviter_hash = ? AND created_at >= ? AND created_at < ?
                """,
                (user_hash, ts_start, ts_next),
            ).fetchone()
        if inv_row and inv_row["inviter_hash"]:
            inviter_name, _, _ = _resolve_user_name(conn, inv_row["inviter_hash"])
        if cnt_row:
            invited_count = int(cnt_row["cnt"])

    # 2. 识图观测统计
    obs_where = "sender_hash = ? AND observed_day BETWEEN ? AND ?"
    obs_params: list[object] = [user_hash, day_start, day_end]
    if chat_hash:
        obs_where = "chat_hash = ? AND " + obs_where
        obs_params.insert(0, chat_hash)

    hourly = [0] * 24
    monthly = [0] * 12
    day_counter: Counter[str] = Counter()
    label_counter: Counter[str] = Counter()

    for row in conn.execute(
        f"SELECT final_label, observed_at, observed_day FROM observations WHERE {obs_where}",
        tuple(obs_params),
    ).fetchall():
        label_counter[str(row["final_label"])] += 1
        obs_day = str(row["observed_day"])
        day_counter[obs_day] += 1
        dt = _parse_local_datetime(row["observed_at"])
        if dt is not None:
            hourly[dt.hour] += 1
            monthly[dt.month - 1] += 1
        elif len(obs_day) >= 7 and obs_day[5:7].isdigit():
            m = int(obs_day[5:7])
            if 1 <= m <= 12:
                monthly[m - 1] += 1

    nailong_count = label_counter.get("nailong", 0)
    naiwa_count = label_counter.get("naiwa", 0)
    other_count = label_counter.get("other", 0)
    total_observations = sum(label_counter.values())
    milk_percent = (
        round((nailong_count + naiwa_count) * 100.0 / total_observations, 1)
        if total_observations
        else 0.0
    )
    active_days = len(day_counter)
    busiest_day: str | None = None
    busiest_day_count = 0
    if day_counter:
        busiest_day, busiest_day_count = day_counter.most_common(1)[0]
    peak_hour: int | None = None
    if any(hourly):
        peak_hour = max(range(24), key=lambda h: hourly[h])

    # 3. 首发图鉴资产统计
    disc_row = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM assets
        WHERE discoverer_hash = ?
          AND label IN ('nailong', 'naiwa')
          AND first_seen_at >= ? AND first_seen_at < ?
        """,
        (user_hash, ts_start, ts_next),
    ).fetchone()
    discovered_count = int(disc_row["cnt"]) if disc_row else 0

    weird_discovered_count = 0
    if _table_exists(conn, "weird_assets"):
        w_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM assets a
            JOIN weird_assets w ON w.asset_id = a.id
            WHERE a.discoverer_hash = ?
              AND a.first_seen_at >= ? AND a.first_seen_at < ?
            """,
            (user_hash, ts_start, ts_next),
        ).fetchone()
        weird_discovered_count = int(w_row["cnt"]) if w_row else 0

    top_disc_row = conn.execute(
        """
        SELECT id, label, seen_count, file_name, description, discoverer_name
        FROM assets
        WHERE discoverer_hash = ?
          AND label IN ('nailong', 'naiwa')
          AND first_seen_at >= ? AND first_seen_at < ?
        ORDER BY seen_count DESC, first_seen_at ASC
        LIMIT 1
        """,
        (user_hash, ts_start, ts_next),
    ).fetchone()
    top_discovered_asset = _to_highlight_asset(top_disc_row)

    rarest_disc_row = conn.execute(
        """
        SELECT id, label, seen_count, file_name, description, discoverer_name
        FROM assets
        WHERE discoverer_hash = ?
          AND label IN ('nailong', 'naiwa')
          AND first_seen_at >= ? AND first_seen_at < ?
        ORDER BY seen_count ASC, first_seen_at DESC
        LIMIT 1
        """,
        (user_hash, ts_start, ts_next),
    ).fetchone()
    rarest_discovered_asset = _to_highlight_asset(rarest_disc_row)
    if (
        top_discovered_asset
        and rarest_discovered_asset
        and top_discovered_asset.asset_id == rarest_discovered_asset.asset_id
    ):
        rarest_discovered_asset = None

    favorite_sticker_count = 0
    if _table_exists(conn, "sticker_favorites"):
        fav_where = "sender_hash = ? AND created_at >= ? AND created_at < ?"
        fav_params: list[object] = [user_hash, ts_start, ts_next]
        if chat_hash:
            fav_where = "chat_hash = ? AND " + fav_where
            fav_params.insert(0, chat_hash)
        fav_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM sticker_favorites WHERE {fav_where}",
            tuple(fav_params),
        ).fetchone()
        favorite_sticker_count = int(fav_row["cnt"]) if fav_row else 0

    # 4. 奶家人每日配对
    pair_count = 0
    reroll_count = 0
    best_partner: PartnerSummary | None = None
    if _table_exists(conn, "milk_daily_pairs"):
        p_where = "user_hash = ? AND pair_day BETWEEN ? AND ?"
        p_params: list[object] = [user_hash, day_start, day_end]
        if chat_hash:
            p_where = "chat_hash = ? AND " + p_where
            p_params.insert(0, chat_hash)
        p_agg = conn.execute(
            f"""
            SELECT COUNT(*) AS cnt, COALESCE(SUM(rerolled), 0) AS rerolls
            FROM milk_daily_pairs WHERE {p_where}
            """,
            tuple(p_params),
        ).fetchone()
        if p_agg:
            pair_count = int(p_agg["cnt"])
            reroll_count = int(p_agg["rerolls"])
        partner_row = conn.execute(
            f"""
            SELECT partner_hash, COUNT(*) AS cnt,
                   ROUND(AVG(compatibility)) AS avg_c,
                   MAX(compatibility) AS max_c
            FROM milk_daily_pairs
            WHERE {p_where}
            GROUP BY partner_hash
            ORDER BY cnt DESC, avg_c DESC
            LIMIT 1
            """,
            tuple(p_params),
        ).fetchone()
        if partner_row:
            p_name, _, _ = _resolve_user_name(conn, str(partner_row["partner_hash"]))
            best_partner = PartnerSummary(
                partner_hash=str(partner_row["partner_hash"]),
                partner_name=p_name,
                pair_count=int(partner_row["cnt"]),
                avg_compatibility=int(partner_row["avg_c"] or 0),
                max_compatibility=int(partner_row["max_c"] or 0),
            )

    # 5. 奶签运势
    fortune_days = 0
    fortune_top_tier: str | None = None
    if _table_exists(conn, "milk_fortunes"):
        f_where = "sender_hash = ? AND fortune_day BETWEEN ? AND ?"
        f_params: list[object] = [user_hash, day_start, day_end]
        if chat_hash:
            f_where = "chat_hash = ? AND " + f_where
            f_params.insert(0, chat_hash)
        f_rows = conn.execute(
            f"SELECT payload FROM milk_fortunes WHERE {f_where}",
            tuple(f_params),
        ).fetchall()
        fortune_days = len(f_rows)
        best_score = -1
        for f_row in f_rows:
            try:
                data = json.loads(f_row["payload"])
            except Exception:
                continue
            score = int(data.get("score", 0)) if isinstance(data, dict) else 0
            title = str(data.get("title", "")).strip() if isinstance(data, dict) else ""
            if score > best_score and title:
                best_score = score
                fortune_top_tier = f"{title}（{score}分）"

    # 6. 盲盒猜图
    guess_wins = 0
    guess_score = 0
    if _table_exists(conn, "guess_rounds"):
        g_where = "winner_hash = ? AND settled_at >= ? AND settled_at < ?"
        g_params: list[object] = [user_hash, ts_start, ts_next]
        if chat_hash:
            g_where = "chat_hash = ? AND " + g_where
            g_params.insert(0, chat_hash)
        g_row = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM guess_rounds WHERE {g_where}",
            tuple(g_params),
        ).fetchone()
        guess_wins = int(g_row["cnt"]) if g_row else 0
        guess_score = guess_wins

    # 7. 漂流瓶
    drift_sent_count = 0
    drift_comment_count = 0
    if _table_exists(conn, "drift_bottle_letters"):
        dl_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM drift_bottle_letters WHERE author_hash = ?",
            (user_hash,),
        ).fetchone()
        drift_sent_count = int(dl_row["cnt"]) if dl_row else 0
    if _table_exists(conn, "drift_bottle_comments"):
        dc_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM drift_bottle_comments WHERE author_hash = ?",
            (user_hash,),
        ).fetchone()
        drift_comment_count = int(dc_row["cnt"]) if dc_row else 0

    # 8. 奶家大赛
    contest_entry_count = 0
    contest_cheer_count = 0
    if _table_exists(conn, "contest_entries"):
        ce_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM contest_entries
            WHERE author_hash = ? AND active = 1
              AND created_at >= ? AND created_at < ?
            """,
            (user_hash, ts_start, ts_next),
        ).fetchone()
        contest_entry_count = int(ce_row["cnt"]) if ce_row else 0
    if _table_exists(conn, "contest_cheers"):
        cc_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM contest_cheers
            WHERE sender_hash = ? AND cheer_day BETWEEN ? AND ?
            """,
            (user_hash, day_start, day_end),
        ).fetchone()
        contest_cheer_count = int(cc_row["cnt"]) if cc_row else 0

    (
        faction,
        faction_badge,
        time_persona,
        title,
        title_subtitle,
        roast_comment,
        tags,
    ) = derive_personal_persona(
        year=year,
        display_name=display_name,
        milk_name=milk_name,
        total_observations=total_observations,
        nailong_count=nailong_count,
        naiwa_count=naiwa_count,
        milk_percent=milk_percent,
        discovered_count=discovered_count,
        weird_discovered_count=weird_discovered_count,
        peak_hour=peak_hour,
        pair_count=pair_count,
        reroll_count=reroll_count,
        best_partner=best_partner,
        fortune_days=fortune_days,
        guess_wins=guess_wins,
        invited_count=invited_count,
        drift_sent_count=drift_sent_count,
        contest_entry_count=contest_entry_count,
    )

    return PersonalAnnualReport(
        year=year,
        user_hash=user_hash,
        chat_hash=chat_hash,
        display_name=display_name,
        milk_name=milk_name,
        first_seen_at=first_seen_at,
        companion_days=companion_days,
        inviter_name=inviter_name,
        invited_count=invited_count,
        total_observations=total_observations,
        nailong_count=nailong_count,
        naiwa_count=naiwa_count,
        other_count=other_count,
        milk_percent=milk_percent,
        active_days=active_days,
        busiest_day=busiest_day,
        busiest_day_count=busiest_day_count,
        peak_hour=peak_hour,
        hourly_counts=tuple(hourly),
        monthly_counts=tuple(monthly),
        discovered_count=discovered_count,
        weird_discovered_count=weird_discovered_count,
        top_discovered_asset=top_discovered_asset,
        rarest_discovered_asset=rarest_discovered_asset,
        favorite_sticker_count=favorite_sticker_count,
        pair_count=pair_count,
        reroll_count=reroll_count,
        best_partner=best_partner,
        fortune_days=fortune_days,
        fortune_top_tier=fortune_top_tier,
        guess_wins=guess_wins,
        guess_score=guess_score,
        drift_sent_count=drift_sent_count,
        drift_comment_count=drift_comment_count,
        contest_entry_count=contest_entry_count,
        contest_cheer_count=contest_cheer_count,
        faction=faction,
        faction_badge=faction_badge,
        time_persona=time_persona,
        title=title,
        title_subtitle=title_subtitle,
        roast_comment=roast_comment,
        tags=tags,
    )


def build_group_annual_report(
    conn: sqlite3.Connection,
    *,
    year: int,
    chat_hash: str,
) -> GroupAnnualReport:
    """聚合生成群年度报告。"""
    day_start, day_end, ts_start, ts_next = _year_bounds(year)

    member_count = 0
    if _table_exists(conn, "milk_group_members"):
        m_row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM milk_group_members WHERE chat_hash = ?",
            (chat_hash,),
        ).fetchone()
        member_count = int(m_row["cnt"]) if m_row else 0

    hourly = [0] * 24
    monthly = [0] * 12
    day_counter: Counter[str] = Counter()
    label_counter: Counter[str] = Counter()
    sender_counter: Counter[str] = Counter()
    asset_counter: Counter[int] = Counter()

    for row in conn.execute(
        """
        SELECT sender_hash, asset_id, final_label, observed_at, observed_day
        FROM observations
        WHERE chat_hash = ? AND observed_day BETWEEN ? AND ?
        """,
        (chat_hash, day_start, day_end),
    ).fetchall():
        label = str(row["final_label"])
        label_counter[label] += 1
        obs_day = str(row["observed_day"])
        day_counter[obs_day] += 1
        if label in ("nailong", "naiwa"):
            sender_counter[str(row["sender_hash"])] += 1
            asset_counter[int(row["asset_id"])] += 1
        dt = _parse_local_datetime(row["observed_at"])
        if dt is not None:
            hourly[dt.hour] += 1
            monthly[dt.month - 1] += 1
        elif len(obs_day) >= 7 and obs_day[5:7].isdigit():
            m = int(obs_day[5:7])
            if 1 <= m <= 12:
                monthly[m - 1] += 1

    nailong_count = label_counter.get("nailong", 0)
    naiwa_count = label_counter.get("naiwa", 0)
    other_count = label_counter.get("other", 0)
    total_observations = sum(label_counter.values())
    milk_percent = (
        round((nailong_count + naiwa_count) * 100.0 / total_observations, 1)
        if total_observations
        else 0.0
    )
    active_days = len(day_counter)
    busiest_day: str | None = None
    busiest_day_count = 0
    if day_counter:
        busiest_day, busiest_day_count = day_counter.most_common(1)[0]
    peak_hour: int | None = None
    if any(hourly):
        peak_hour = max(range(24), key=lambda h: hourly[h])

    # 群活跃玩法计数
    chain_reply_count = 0
    if _table_exists(conn, "chain_replies"):
        r = conn.execute(
            "SELECT COUNT(*) AS cnt FROM chain_replies WHERE chat_hash = ? AND sent_at >= ? AND sent_at < ?",
            (chat_hash, ts_start, ts_next),
        ).fetchone()
        chain_reply_count = int(r["cnt"]) if r else 0

    guess_round_count = 0
    top_guessers_raw: list[tuple[str, int, str]] = []
    if _table_exists(conn, "guess_rounds"):
        r = conn.execute(
            "SELECT COUNT(*) AS cnt FROM guess_rounds WHERE chat_hash = ? AND started_at >= ? AND started_at < ?",
            (chat_hash, ts_start, ts_next),
        ).fetchone()
        guess_round_count = int(r["cnt"]) if r else 0
        for gr in conn.execute(
            """
            SELECT winner_hash, COALESCE(MAX(winner_name), '') AS wname, COUNT(*) AS wins
            FROM guess_rounds
            WHERE chat_hash = ? AND winner_hash IS NOT NULL
              AND settled_at >= ? AND settled_at < ?
            GROUP BY winner_hash
            ORDER BY wins DESC
            LIMIT 5
            """,
            (chat_hash, ts_start, ts_next),
        ).fetchall():
            top_guessers_raw.append((str(gr["winner_hash"]), int(gr["wins"]), str(gr["wname"])))

    fortune_count = 0
    if _table_exists(conn, "milk_fortunes"):
        r = conn.execute(
            "SELECT COUNT(*) AS cnt FROM milk_fortunes WHERE chat_hash = ? AND fortune_day BETWEEN ? AND ?",
            (chat_hash, day_start, day_end),
        ).fetchone()
        fortune_count = int(r["cnt"]) if r else 0

    pair_record_count = 0
    top_pairs_raw: list[tuple[str, str, int, int]] = []
    if _table_exists(conn, "milk_daily_pairs"):
        r = conn.execute(
            "SELECT COUNT(*) AS cnt FROM milk_daily_pairs WHERE chat_hash = ? AND pair_day BETWEEN ? AND ?",
            (chat_hash, day_start, day_end),
        ).fetchone()
        pair_record_count = int(r["cnt"]) if r else 0
        for pr in conn.execute(
            """
            SELECT
                CASE WHEN user_hash < partner_hash THEN user_hash ELSE partner_hash END AS left_h,
                CASE WHEN user_hash < partner_hash THEN partner_hash ELSE user_hash END AS right_h,
                COUNT(*) AS cnt,
                ROUND(AVG(compatibility)) AS avg_c
            FROM milk_daily_pairs
            WHERE chat_hash = ? AND pair_day BETWEEN ? AND ?
            GROUP BY left_h, right_h
            ORDER BY cnt DESC, avg_c DESC
            LIMIT 5
            """,
            (chat_hash, day_start, day_end),
        ).fetchall():
            top_pairs_raw.append(
                (str(pr["left_h"]), str(pr["right_h"]), int(pr["cnt"]), int(pr["avg_c"] or 0))
            )

    drift_bottle_count = 0
    if _table_exists(conn, "drift_bottles"):
        r = conn.execute(
            "SELECT COUNT(*) AS cnt FROM drift_bottles WHERE chat_hash = ? AND created_at >= ? AND created_at < ?",
            (chat_hash, ts_start, ts_next),
        ).fetchone()
        drift_bottle_count = int(r["cnt"]) if r else 0

    top_inviters_raw: list[tuple[str, int]] = []
    if _table_exists(conn, "milk_kinships"):
        for ir in conn.execute(
            """
            SELECT inviter_hash, COUNT(*) AS cnt
            FROM milk_kinships
            WHERE chat_hash = ? AND created_at >= ? AND created_at < ?
            GROUP BY inviter_hash
            ORDER BY cnt DESC
            LIMIT 5
            """,
            (chat_hash, ts_start, ts_next),
        ).fetchall():
            top_inviters_raw.append((str(ir["inviter_hash"]), int(ir["cnt"])))

    # 本群首发猎人榜（在群里发过图且为首发者的资产）
    top_hunters_raw: list[tuple[str, int, str]] = []
    for hr in conn.execute(
        """
        SELECT a.discoverer_hash, COALESCE(MAX(a.discoverer_name), '') AS dname, COUNT(DISTINCT a.id) AS cnt
        FROM assets a
        JOIN observations o ON o.asset_id = a.id
        WHERE o.chat_hash = ?
          AND a.discoverer_hash IS NOT NULL
          AND a.label IN ('nailong', 'naiwa')
          AND a.first_seen_at >= ? AND a.first_seen_at < ?
        GROUP BY a.discoverer_hash
        ORDER BY cnt DESC
        LIMIT 5
        """,
        (chat_hash, ts_start, ts_next),
    ).fetchall():
        top_hunters_raw.append((str(hr["discoverer_hash"]), int(hr["cnt"]), str(hr["dname"])))

    # 批量解析用户名
    all_hashes: set[str] = set()
    all_hashes.update(h for h, _ in sender_counter.most_common(5))
    all_hashes.update(h for h, _, _ in top_hunters_raw)
    all_hashes.update(h for h, _, _ in top_guessers_raw)
    all_hashes.update(h for h, _ in top_inviters_raw)
    for lh, rh, _, _ in top_pairs_raw:
        all_hashes.add(lh)
        all_hashes.add(rh)
    names_map = _resolve_names_batch(conn, all_hashes)

    top_senders = tuple(
        RankingEntry(name=names_map.get(h, "神秘奶友"), value=cnt)
        for h, cnt in sender_counter.most_common(5)
    )
    top_hunters = tuple(
        RankingEntry(name=names_map.get(h) or fallback or "神秘猎人", value=cnt)
        for h, cnt, fallback in top_hunters_raw
    )
    top_guessers = tuple(
        RankingEntry(name=names_map.get(h) or fallback or "猜图高手", value=wins)
        for h, wins, fallback in top_guessers_raw
    )
    top_inviters = tuple(
        RankingEntry(name=names_map.get(h, "热心奶友"), value=cnt)
        for h, cnt in top_inviters_raw
    )
    top_pairs = tuple(
        PairRankingEntry(
            left_name=names_map.get(lh, "神秘奶友"),
            right_name=names_map.get(rh, "神秘奶友"),
            pair_count=cnt,
            avg_compatibility=avg_c,
        )
        for lh, rh, cnt, avg_c in top_pairs_raw
    )

    # 本群年度 Top 3 刷屏表情
    top_assets: list[HighlightAsset] = []
    for asset_id, group_seen in asset_counter.most_common(3):
        a_row = conn.execute(
            "SELECT id, label, seen_count, file_name, description, discoverer_name FROM assets WHERE id = ?",
            (asset_id,),
        ).fetchone()
        if a_row:
            top_assets.append(
                HighlightAsset(
                    asset_id=int(a_row["id"]),
                    label=str(a_row["label"]),
                    seen_count=int(group_seen),
                    file_name=str(a_row["file_name"]),
                    description=a_row["description"],
                    discoverer_name=a_row["discoverer_name"],
                )
            )

    faction, title, title_subtitle, roast_comment, tags = derive_group_persona(
        year=year,
        total_observations=total_observations,
        nailong_count=nailong_count,
        naiwa_count=naiwa_count,
        milk_percent=milk_percent,
        busiest_day=busiest_day,
        busiest_day_count=busiest_day_count,
        guess_round_count=guess_round_count,
    )

    return GroupAnnualReport(
        year=year,
        chat_hash=chat_hash,
        member_count=member_count,
        total_observations=total_observations,
        nailong_count=nailong_count,
        naiwa_count=naiwa_count,
        other_count=other_count,
        milk_percent=milk_percent,
        active_days=active_days,
        busiest_day=busiest_day,
        busiest_day_count=busiest_day_count,
        peak_hour=peak_hour,
        hourly_counts=tuple(hourly),
        monthly_counts=tuple(monthly),
        chain_reply_count=chain_reply_count,
        guess_round_count=guess_round_count,
        fortune_count=fortune_count,
        pair_record_count=pair_record_count,
        drift_bottle_count=drift_bottle_count,
        top_senders=top_senders,
        top_hunters=top_hunters,
        top_guessers=top_guessers,
        top_inviters=top_inviters,
        top_pairs=top_pairs,
        top_assets=tuple(top_assets),
        faction=faction,
        title=title,
        title_subtitle=title_subtitle,
        roast_comment=roast_comment,
        tags=tags,
    )
