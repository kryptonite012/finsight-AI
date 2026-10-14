"""Import every model so Alembic autogenerate and ``Base.metadata`` see the full schema."""

from app.models.data import CleaningAuditRecord, CleaningJob, Dataset
from app.models.market import (
    CorporateAction,
    DataSource,
    DataSourceLog,
    LiveQuote,
    MarketHoliday,
    MarketPrice,
    Symbol,
)
from app.models.news import (
    AnalystFeedback,
    ArticleTicker,
    ClaimEvidence,
    CredibilityAssessment,
    EvidenceDocument,
    ExtractedClaim,
    NewsArticle,
    SavedArticle,
    SentimentAssessment,
    SentimentSnapshot,
    SourceReputationEvent,
)
from app.models.portfolio import (
    Holding,
    Portfolio,
    PortfolioDecision,
    PortfolioValuation,
    SimulatedOrder,
    Trade,
)
from app.models.research import (
    Backtest,
    BacktestMetric,
    BacktestSeries,
    BacktestTrade,
    DatasetRegistryEntry,
    Experiment,
    ModelVersion,
    Report,
    TrainingRun,
)
from app.models.system import (
    AlertEvent,
    AlertRule,
    AppEvent,
    AuditLog,
    Job,
    Notification,
    SupportMessage,
    SupportTicket,
)
from app.models.users import PasswordResetToken, RefreshToken, User, UserPreferences, Watchlist, WatchlistItem

__all__ = [
    "AlertEvent", "AlertRule", "AnalystFeedback", "AppEvent", "ArticleTicker", "AuditLog", "Backtest",
    "BacktestMetric", "BacktestSeries", "BacktestTrade", "ClaimEvidence", "CleaningAuditRecord", "CleaningJob",
    "CorporateAction", "CredibilityAssessment", "DataSource", "DataSourceLog", "Dataset", "DatasetRegistryEntry",
    "EvidenceDocument", "Experiment", "ExtractedClaim", "Holding", "Job", "LiveQuote", "MarketHoliday", "MarketPrice",
    "ModelVersion", "NewsArticle", "Notification", "PasswordResetToken", "Portfolio", "PortfolioDecision",
    "PortfolioValuation", "RefreshToken", "Report", "SavedArticle", "SentimentAssessment", "SentimentSnapshot",
    "SimulatedOrder", "SourceReputationEvent", "SupportMessage", "SupportTicket", "Symbol", "Trade", "TrainingRun", "User",
    "UserPreferences", "Watchlist", "WatchlistItem",
]
