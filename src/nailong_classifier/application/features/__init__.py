"""可插拔的应用功能协议。"""

from .admin import AdminFeature, AdminRequest
from .annual_report import AnnualReportFeature, AnnualReportRequest
from .base import FeatureHandler, Workload
from .callback import CallbackFeature
from .christmas import ChristmasEventFeature, ChristmasEventRequest
from .contest import ContestFeature, ContestRequest
from .flux_roast import FluxRoastFeature, FluxRoastRequest
from .gaussian_splat import GaussianSplatFeature, GaussianSplatRequest
from .help import HelpFeature
from .milk_network import MilkNetworkFeature, MilkNetworkRequest
from .milk_plan import MilkPlanFeature, MilkPlanRequest
from .pixel_art import PixelArtFeature, PixelArtRequest
from .quotes import QuoteFeature, QuoteRequest
from .social import SocialImportFeature
from .speech import SpeechFeature, SpeechRequest
from .sticker_dub import StickerDubFeature, StickerDubRequest
from .stickers import StickerFeature, StickerRequest
from .system import InitializationFeature

__all__ = [
    "FeatureHandler",
    "AdminFeature",
    "AdminRequest",
    "AnnualReportFeature",
    "AnnualReportRequest",
    "CallbackFeature",
    "ChristmasEventFeature",
    "ChristmasEventRequest",
    "ContestFeature",
    "ContestRequest",
    "FluxRoastFeature",
    "FluxRoastRequest",
    "GaussianSplatFeature",
    "GaussianSplatRequest",
    "HelpFeature",
    "InitializationFeature",
    "MilkNetworkFeature",
    "MilkNetworkRequest",
    "MilkPlanFeature",
    "MilkPlanRequest",
    "PixelArtFeature",
    "PixelArtRequest",
    "QuoteFeature",
    "QuoteRequest",
    "SocialImportFeature",
    "SpeechFeature",
    "SpeechRequest",
    "StickerDubFeature",
    "StickerDubRequest",
    "StickerFeature",
    "StickerRequest",
    "Workload",
]
