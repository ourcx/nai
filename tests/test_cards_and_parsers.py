from __future__ import annotations

import argparse
import ast
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace

import pytest

from nailong_classifier.application import cards, command_parsers, help_render
from nailong_classifier.classification.model import Prediction
from nailong_classifier.domain.milk_fortune import make_milk_fortune
from nailong_classifier.domain.rarity import Rarity
from nailong_classifier.persistence.storage import (
    AssetRecord,
    CatalogStats,
    DailyStats,
    ObservationRecord,
)

APP_DIR = Path(__file__).resolve().parents[1] / "src" / "nailong_classifier" / "application"


def test_extracted_modules_never_import_bot_or_adapters() -> None:
    forbidden = {"bot", "adapters"}
    for filename in ("cards.py", "help_render.py", "command_parsers.py"):
        path = APP_DIR / filename
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not (set(alias.name.split(".")) & forbidden), (
                        f"{filename} imports forbidden module {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                for alias in node.names:
                    imported = ".".join(p for p in (module, alias.name) if p)
                    assert not (set(imported.split(".")) & forbidden), (
                        f"{filename} imports forbidden symbol {imported}"
                    )


def test_banner_configs_and_choose_card_banner() -> None:
    assert cards.CARD_ASSET_DIR.name == "assets"
    assert "usage" in cards.MILK_PLAN_BANNERS
    assert "christmas" in cards.MILK_PLAN_BANNERS
    assert "drift-bottle" in cards.DRIFT_BOTTLE_BANNERS
    assert cards.MILK_PLAN_QR_PATH.name == "card-qr-milk-plan.png"
    assert cards.FREE_KINSHIP_ACCEPT_ACTION == "free_kinship_accept"
    assert cards.HATCH_MILK_EGG_ACTION == "hatch_milk_egg"

    variant, banner = cards.choose_card_banner("nailong")
    assert variant == "nailong"
    assert banner["cache_key"] == "nailong-card-banner-v1"

    random_variant, random_banner = cards.choose_card_banner("nonexistent-variant")
    assert random_variant in cards.CARD_BANNERS
    assert "source" in random_banner


def test_build_unified_card_variants() -> None:
    basic = cards.build_unified_card(
        "测试标题",
        [{"tag": "markdown", "content": "正文内容"}],
        summary="测试摘要",
    )
    assert basic["schema"] == "2.0"
    assert basic["config"]["summary"]["content"] == "测试摘要"
    assert basic["header"] == {"title": {"tag": "plain_text", "content": "测试标题"}}
    assert len(basic["body"]["elements"]) == 1

    with_str_banner = cards.build_unified_card(
        "带横幅",
        [{"tag": "markdown", "content": "hello"}],
        summary="摘要",
        template="orange",
        banner="img_v3_test",
    )
    assert with_str_banner["header"]["template"] == "orange"
    assert with_str_banner["body"]["elements"][0]["tag"] == "img"
    assert with_str_banner["body"]["elements"][0]["img_key"] == "img_v3_test"

    with_dict_banner = cards.build_unified_card(
        "配置横幅",
        [{"tag": "markdown", "content": "body"}],
        summary="摘要",
        banner={"img_key": "img_v3_cfg", "alt": "自定义", "transparent": True},
    )
    img_node = with_dict_banner["body"]["elements"][0]
    assert img_node["img_key"] == "img_v3_cfg"
    assert img_node["alt"]["content"] == "自定义"
    assert img_node["transparent"] is True


def test_build_banner_reply_card_wraps_and_injects_mention() -> None:
    base = cards.build_free_kinship_proposal_card(
        bond_id=42,
        proposer_name="奶甲",
        target_name="奶乙",
    )
    wrapped = cards.build_banner_reply_card(
        base,
        mention_open_id="ou_target_1",
        banner_variant="nailong",
        collapsible=True,
    )
    assert "header" not in wrapped
    container = wrapped["body"]["elements"][0]
    assert container["tag"] == "interactive_container"
    assert any(
        el.get("tag") == "markdown" and "<at id=ou_target_1></at>" in el.get("content", "")
        for el in container["elements"]
    )
    panel = next(el for el in container["elements"] if el.get("tag") == "collapsible_panel")
    # Callback payload inside buttons should carry _mention_open_id and _banner_variant
    serialized = str(panel)
    assert "'_mention_open_id': 'ou_target_1'" in serialized
    assert "'_banner_variant': 'nailong'" in serialized


def test_core_card_builders() -> None:
    stats = DailyStats(total=10, nailong=5, naiwa=3, other=2, new_nailong=1)
    daily_card = cards.build_daily_stats_card(stats, image_key="img_daily")
    assert daily_card["schema"] == "2.0"
    assert "今日含奶量" in daily_card["config"]["summary"]["content"]

    fortune = make_milk_fortune(chat_id="chat_1", sender_id="user_1", day="2026-12-24")
    fortune_card = cards.build_milk_fortune_card(
        fortune, day="2026-12-24", milk_name="奶龙王", quote_text="鸡腿第一"
    )
    assert fortune_card["schema"] == "2.0"
    assert str(fortune.score) in fortune_card["config"]["summary"]["content"]

    asset = AssetRecord(
        id=7,
        sha256="deadbeef",
        label="nailong",
        confidence=0.95,
        path=Path("/tmp/a.png"),
        first_seen_at="2026-12-24T00:00:00",
        seen_count=3,
        corrected=False,
        origin="collected",
        discoverer_name="奶友",
    )
    obs = ObservationRecord(id=99, asset=asset, is_new_asset=True, is_new_observation=True)
    pred = Prediction(
        label="nailong",
        confidence=0.95,
        scores={"nailong": 0.95, "naiwa": 0.03, "other": 0.02},
        accepted=True,
        yellow_ratio=0.6,
    )
    rarity = Rarity(name="稀有", stars=3, seen_count=3, note="不常见")
    pred_card = cards.build_prediction_card(obs, pred, rarity, image_key="img_pred")
    assert pred_card["schema"] == "2.0"
    confirm_card = cards.build_correction_confirmation_card(obs, rarity, image_key="img_pred")
    assert "#0007" in confirm_card["config"]["summary"]["content"]

    open_sil = cards.build_silhouette_card(
        round_id=1, series="经典", rarity_label="SSR", image_key="img_s", state="open"
    )
    assert open_sil["header"]["template"] == "yellow"
    solved_sil = cards.build_silhouette_card(
        round_id=1,
        series="经典",
        rarity_label="SSR",
        image_key="img_s",
        state="solved",
        character="奶幽灵",
        winner_label="奶甲",
        score=2,
    )
    assert solved_sil["header"]["template"] == "green"

    post = cards.build_catalog_post(
        [asset],
        ["img_k1"],
        CatalogStats(total=10, nailong=6, naiwa=4, today_new=2),
    )
    assert post["zh_cn"]["title"] == "奶龙图鉴"
    assert len(post["zh_cn"]["content"]) == 3


def test_help_render_and_mod_registry_injection() -> None:
    fake_entry_normal = SimpleNamespace(
        section="创作", command="测试Mod", summary="这是一个测试Mod"
    )
    fake_entry_contest = SimpleNamespace(section="创作", command="奶蛙大赛", summary="大赛说明")
    fake_mods = [
        SimpleNamespace(spec=SimpleNamespace(mod_id="demo", help_entries=(fake_entry_normal,))),
        SimpleNamespace(spec=SimpleNamespace(mod_id="contest", help_entries=(fake_entry_contest,))),
    ]

    class FakeModRegistry:
        def active_mods(self, *, now: datetime | None = None):
            del now
            return fake_mods

        def help_text_for_section(self, section: str, *, now: datetime | None = None) -> str:
            del now
            if section == "创作":
                return "测试Mod\n这是一个测试Mod\n\n奶蛙大赛\n大赛说明"
            return ""

    feishu_help = help_render.format_help_message(
        time(23, 55),
        platform="feishu",
        section="创作",
        mod_registry=FakeModRegistry(),  # type: ignore[arg-type]
    )
    assert "测试Mod" in feishu_help
    assert "奶蛙大赛" in feishu_help

    qq_help = help_render.format_help_message(
        time(23, 55),
        platform="qq",
        section="创作",
        mod_registry=FakeModRegistry(),  # type: ignore[arg-type]
    )
    assert "测试Mod" in qq_help
    assert "大赛说明" not in qq_help

    # QQ buttons obey <= 5 rows and <= 5 buttons per row
    for section in (None, *help_render.HELP_SECTION_ALIASES):
        rows = help_render.build_qq_help_buttons(section, speech_enabled=True)
        assert 1 <= len(rows) <= 5
        assert all(1 <= len(row) <= 5 for row in rows)

    card = help_render.build_help_card(feishu_help, section="创作")
    assert card["schema"] == "2.0"
    assert card["header"]["title"]["content"] == "奶龙玩法 · 创作"


def test_command_parsers_and_formatters() -> None:
    assert command_parsers.normalize_colloquial_command("/抽签！") == "今日奶运"
    assert command_parsers.normalize_colloquial_command("帮我开个盲盒") == "奶家族盲盒"
    assert command_parsers.normalize_colloquial_command("\u200b/热梗") == "热梗"

    assert command_parsers.parse_help_section("help 奶签") == "奶签"
    assert command_parsers.parse_help_section("帮助 语音") == "语音"
    assert command_parsers.suggest_command("抽盲盒") is not None

    assert command_parsers.parse_correction_command("纠正为奶龙") == "nailong"
    assert command_parsers.parse_correction_command("改成 奶蛙") == "naiwa"
    assert command_parsers.parse_correction_command("随便说说") is None

    assert command_parsers.parse_correction_card_action(
        {"action": "correct_label", "observation_id": 12, "label": "nailong", "image_key": "img_1"}
    ) == (12, "nailong", "img_1")
    assert command_parsers.parse_correction_card_action({"action": "other"}) is None

    assert command_parsers.parse_milk_avatar_command("奶龙化") == "nailong"
    assert command_parsers.parse_milk_avatar_command("奶蛙化") == "naiwa"
    assert command_parsers.parse_speech_command("奶龙说：鸡腿") == "鸡腿"
    assert command_parsers.parse_naiwa_speech_command("奶蛙大笑") == "哈哈哈哈哈哈哈哈！"
    assert command_parsers.parse_nainiang_speech_command("奶娘说 你好") == "你好"

    assert command_parsers.is_milk_name_command("求赐名")
    assert command_parsers.is_milk_name_command("帮我换个奶名")
    assert not command_parsers.is_milk_name_command("取奶名 奶狗")
    assert command_parsers.parse_custom_milk_name_command("取奶名 奶狗") == "奶狗"
    assert command_parsers.is_milk_name_grant_for_other_command("给小七求赐名")

    assert command_parsers.parse_fortune_collection_command("奶签历史 2") == ("奶签历史", "2")
    assert command_parsers.parse_milk_family_album_command("图鉴榜") == ("board", "")
    assert command_parsers.parse_silhouette_command("猜剪影") == "start"
    assert command_parsers.parse_milk_brawl_command("大乱斗 @小七") == ("brawl", "@小七")
    assert command_parsers.parse_free_kinship_command("结奶亲 @小七") == ("propose", "@小七")
    assert command_parsers.parse_free_kinship_command("孵奶蛋") == ("egg", "")
    assert command_parsers.parse_free_kinship_command("断奶亲") == ("dissolve", "")
    assert command_parsers.parse_guess_answer("猜奶蛙") == "naiwa"

    assert command_parsers.parse_daily_report_time("23:55") == time(23, 55)
    assert command_parsers.parse_asset_ids("1, 2, 2, 3") == [1, 2, 3]
    assert command_parsers.parse_douyin_search_keywords("#奶龙, 奶蛙") == ("奶龙", "奶蛙")
    assert command_parsers.parse_douyin_topic_request("看 #奶龙 #奶蛙") == ("奶龙", "奶蛙")
    assert command_parsers.parse_chain_weights("20,40,30") == (20, 40, 30)

    with pytest.raises(argparse.ArgumentTypeError):
        command_parsers.parse_chain_weights("0,0,0")
