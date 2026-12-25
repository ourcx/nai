"""可插拔玩法 Mod SDK 与内置 Mod 注册入口。"""

from __future__ import annotations

from .annual_report_mod import AnnualReportMod
from .base import (
    ActivePredicate,
    BaseBotMod,
    BotMod,
    CardActionHandler,
    ModAITool,
    ModHelpEntry,
    ModSpec,
)
from .christmas_mod import ChristmasMod
from .classic_family_mod import (
    MilkFamilyLookupMod,
    MilkFortuneMod,
    MilkNameForOtherMod,
    MilkNameMod,
    MilkPairMod,
    QQMilkFamilyMod,
)
from .contest_mod import ContestMod
from .family_play_mod import (
    FamilyAlbumMod,
    FamilyBlindBoxMod,
    FamilyEasterEggMod,
    FreeKinshipMod,
    HallOfFameMod,
    MilkBrawlMod,
    SilhouetteGuessMod,
)
from .flux_roast_mod import FluxRoastMod
from .gaussian_splat_mod import GaussianSplatMod
from .guess_catalog_mod import (
    CatalogMod,
    DailyStatsMod,
    GuessGameMod,
    HunterRankingMod,
)
from .image_tools_mod import (
    DouyinTopicMod,
    EnterpriseEmojiMod,
    HdrMilkImageMod,
    ImageCorrectionMod,
    MilkAvatarMod,
    MilkTextMod,
    RandomMilkImageMod,
    WeirdImageMod,
)
from .milk_network_mod import MilkNetworkMod
from .milk_plan_mod import MilkPlanMod
from .pixel_art_mod import PixelArtMod
from .quote_mod import QuoteMod
from .registry import ModRegistry
from .speech_mod import SpeechMod
from .sticker_dub_mod import StickerDubMod
from .sticker_mod import StickerMod


def build_default_mod_registry() -> ModRegistry:
    """构建默认启用的内置 ModRegistry（37 个全量内置 Mod）。"""
    registry = ModRegistry()
    for mod in (
        ChristmasMod(),
        MilkPlanMod(),
        ContestMod(),
        AnnualReportMod(),
        MilkNetworkMod(),
        QuoteMod(),
        FluxRoastMod(),
        SpeechMod(),
        StickerDubMod(),
        PixelArtMod(),
        GaussianSplatMod(),
        StickerMod(),
        FamilyEasterEggMod(),
        FreeKinshipMod(),
        FamilyAlbumMod(),
        FamilyBlindBoxMod(),
        SilhouetteGuessMod(),
        MilkBrawlMod(),
        HallOfFameMod(),
        # 18 经典玩法 Mod
        MilkPairMod(),
        EnterpriseEmojiMod(),
        RandomMilkImageMod(),
        MilkAvatarMod(),
        MilkTextMod(),
        MilkNameForOtherMod(),
        MilkNameMod(),
        MilkFortuneMod(),
        QQMilkFamilyMod(),
        MilkFamilyLookupMod(),
        DouyinTopicMod(),
        HdrMilkImageMod(),
        WeirdImageMod(),
        ImageCorrectionMod(),
        DailyStatsMod(),
        CatalogMod(),
        GuessGameMod(),
        HunterRankingMod(),
    ):
        registry.register(mod)
    return registry


__all__ = [
    "ActivePredicate",
    "AnnualReportMod",
    "BaseBotMod",
    "BotMod",
    "CardActionHandler",
    "CatalogMod",
    "ChristmasMod",
    "ContestMod",
    "DailyStatsMod",
    "DouyinTopicMod",
    "EnterpriseEmojiMod",
    "FamilyAlbumMod",
    "FamilyBlindBoxMod",
    "FamilyEasterEggMod",
    "FluxRoastMod",
    "FreeKinshipMod",
    "GaussianSplatMod",
    "GuessGameMod",
    "HallOfFameMod",
    "HdrMilkImageMod",
    "HunterRankingMod",
    "ImageCorrectionMod",
    "MilkAvatarMod",
    "MilkBrawlMod",
    "MilkFamilyLookupMod",
    "MilkFortuneMod",
    "MilkNameForOtherMod",
    "MilkNameMod",
    "MilkNetworkMod",
    "MilkPairMod",
    "MilkPlanMod",
    "MilkTextMod",
    "ModAITool",
    "ModHelpEntry",
    "ModRegistry",
    "ModSpec",
    "PixelArtMod",
    "QQMilkFamilyMod",
    "QuoteMod",
    "RandomMilkImageMod",
    "SilhouetteGuessMod",
    "SpeechMod",
    "StickerDubMod",
    "StickerMod",
    "WeirdImageMod",
    "build_default_mod_registry",
]
