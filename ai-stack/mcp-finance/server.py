"""
MCP Financial Data Server
=========================
Connects to Finnhub, Alpha Vantage, CoinGecko, and Polygon.io
Provides: stock quotes, crypto prices, portfolio sync, alerts, backtesting

Environment Variables Required:
    FINNHUB_API_KEY     - Finnhub API key (free tier: 60 req/min)
    ALPHAVANTAGE_API_KEY - Alpha Vantage API key (free tier: 25 req/day)
    COINGECKO_API_KEY   - Optional (CoinGecko free tier no key needed)
    POLYGON_API_KEY     - Polygon.io API key (free tier: 50 req/min)

Usage:
    uvicorn server:app --host 0.0.0.0 --port 8000 --reload
"""

import os
import json
import time
import hashlib
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from dataclasses import dataclass, field

import requests
from fastmcp import FastMCP

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Configuration ---
FINNHUB_API_KEY = os.getenv("FINNHUB_API_KEY", "")
ALPHAVANTAGE_API_KEY = os.getenv("ALPHAVANTAGE_API_KEY", "")
POLYGON_API_KEY = os.getenv("POLYGON_API_KEY", "")
COINGECKO_BASE_URL = "https://api.coingecko.com/api/v3"

# Rate limiting
rate_limiters = {}

def rate_limit(key: str, max_requests: int = 60, window_seconds: int = 60):
    """Simple rate limiter decorator."""
    def decorator(func):
        def wrapper(*args, **kwargs):
            current_time = time.time()
            if key not in rate_limiters:
                rate_limiters[key] = []
            rate_limiters[key] = [t for t in rate_limiters[key] if current_time - t < window_seconds]
            if len(rate_limiters[key]) >= max_requests:
                time.sleep(window_seconds - (current_time - rate_limiters[key][0]))
                rate_limiters[key] = [t for t in rate_limiters[key] if current_time - t < window_seconds]
            rate_limiters[key].append(current_time)
            return func(*args, **kwargs)
        return wrapper
    return decorator

# --- API Clients ---

class FinnhubClient:
    """Finnhub API client for stock quotes, historical data, and financials."""
    
    BASE_URL = "https://finnhub.io/api/v1"
    
    @rate_limit("finnhub", 60, 60)
    def get_quote(self, symbol: str) -> dict | None:
        """Get real-time quote for a stock/crypto."""
        try:
            response = requests.get(
                f"{self.BASE_URL}/quote?symbol={symbol}",
                headers={"X-Finnhub-Token": FINNHUB_API_KEY},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
            logger.warning(f"Finnhub error for {symbol}: {response.status_code}")
            return None
        except Exception as e:
            logger.error(f"Finnhub request failed for {symbol}: {e}")
            return None
    
    @rate_limit("finnhub_hist", 60, 60)
    def get_historical(self, symbol: str, days: int = 30) -> list[dict] | None:
        """Get historical OHLCV data."""
        try:
            response = requests.get(
                f"{self.BASE_URL}/stock/candle?symbol={symbol}&resolution=D&days={days}",
                headers={"X-Finnhub-Token": FINNHUB_API_KEY},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"Finnhub historical request failed: {e}")
            return None
    
    @rate_limit("finnhub_news", 30, 60)
    def get_news(self, symbol: str, limit: int = 10) -> list[dict] | None:
        """Get latest news for a symbol."""
        try:
            response = requests.get(
                f"{self.BASE_URL}/company/stock?symbol={symbol}&token={FINNHUB_API_KEY}",
                headers={"X-Finnhub-Token": FINNHUB_API_KEY},
                timeout=10
            )
            if response.status_code == 200:
                data = response.json()
                return data.get("news", [])[:limit]
            return None
        except Exception as e:
            logger.error(f"Finnhub news request failed: {e}")
            return None

class AlphaVantageClient:
    """Alpha Vantage API client for additional financial data."""
    
    BASE_URL = "https://www.alphavantage.co/query"
    
    @rate_limit("alphavantage", 25, 86400)  # 25 req per day
    def get_intraday(self, symbol: str, interval: str = "5min") -> list[dict] | None:
        """Get intraday OHLCV data."""
        try:
            params = {
                "function": "TIME_SERIES_INTRADAY",
                "symbol": symbol,
                "interval": interval,
                "apikey": ALPHAVANTAGE_API_KEY
            }
            response = requests.get(self.BASE_URL, params=params, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if "Time Series (5min)" in data:
                    return list(data["Time Series (5min)"].items())
            return None
        except Exception as e:
            logger.error(f"Alpha Vantage intraday failed: {e}")
            return None

class CoinGeckoClient:
    """CoinGecko API client for crypto data (no key required on free tier)."""
    
    @rate_limit("coingecko", 10, 60)
    def get_price(self, ids: str, vs_currencies: str = "usd") -> dict | None:
        """Get current crypto prices."""
        try:
            response = requests.get(
                f"{COINGECKO_BASE_URL}/simple/price",
                params={"ids": ids, "vs_currencies": vs_currencies, "include_market_cap": True},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"CoinGecko request failed: {e}")
            return None
    
    @rate_limit("coingecko_chart", 3, 60)
    def get_chart(self, id: str, days: int = 7) -> dict | None:
        """Get crypto price chart."""
        try:
            response = requests.get(
                f"{COINGECKO_BASE_URL}/coins/{id}/market_chart",
                params={"vs_currency": "usd", "days": days},
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
            return None
        except Exception as e:
            logger.error(f"CoinGecko chart failed: {e}")
            return None

class PolygonClient:
    """Polygon.io API client for US stock data."""
    
    BASE_URL = "https://api.polygon.io/v3"
    
    @rate_limit("polygon", 50, 60)
    def get_quote(self, ticker: str) -> dict | None:
        """Get real-time quote from Polygon."""
        try:
            response = requests.get(
                f"{self.BASE_URL}/stocks/quotes/{ticker}",
                params={"apiKey": POLYGON_API_KEY},
                timeout=10
            )
            if response.status_code == 200:
                return response.json().get("results", [{}])[0]
            return None
        except Exception as e:
            logger.error(f"Polygon quote failed for {ticker}: {e}")
            return None

# --- Portfolio Manager ---

@dataclass
class Position:
    symbol: str
    quantity: float
    avg_cost: float
    current_price: float = 0.0
    pnl: float = 0.0
    pnl_pct: float = 0.0

class PortfolioManager:
    """Manages portfolio state and P&L calculations."""
    
    def __init__(self, config_path: str = "./workspace/portfolio.json"):
        self.config_path = Path(config_path)
        self.positions: dict[str, Position] = {}
        self.cash_balance: float = 0.0
        self.load()
    
    def load(self):
        """Load portfolio from JSON file."""
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text())
                self.positions = {
                    pos["symbol"]: Position(
                        symbol=pos["symbol"],
                        quantity=pos["quantity"],
                        avg_cost=pos["avg_cost"],
                        current_price=pos.get("current_price", 0),
                        pnl=pos.get("pnl", 0),
                        pnl_pct=pos.get("pnl_pct", 0)
                    )
                    for pos in data.get("positions", [])
                }
                self.cash_balance = data.get("cash_balance", 0.0)
                logger.info(f"Portfolio loaded: {len(self.positions)} positions, ${self.cash_balance:.2f} cash")
            except Exception as e:
                logger.error(f"Failed to load portfolio: {e}")
    
    def save(self):
        """Save portfolio state to JSON file."""
        data = {
            "positions": [
                {"symbol": p.symbol, "quantity": p.quantity, "avg_cost": p.avg_cost,
                 "current_price": p.current_price, "pnl": round(p.pnl, 2), "pnl_pct": round(p.pnl_pct, 2)}
                for p in self.positions.values()
            ],
            "cash_balance": round(self.cash_balance, 2),
            "total_value": round(sum(p.current_price * p.quantity for p in self.positions.values()) + self.cash_balance, 2),
            "timestamp": datetime.now().isoformat()
        }
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(data, indent=2))
        logger.info(f"Portfolio saved: ${data['total_value']:.2f} total value")
    
    def update_prices(self, prices: dict[str, float]):
        """Update current prices and recalculate P&L."""
        for symbol, price in prices.items():
            if symbol in self.positions:
                pos = self.positions[symbol]
                pos.current_price = price
                pos.pnl = (price - pos.avg_cost) * pos.quantity
                pos.pnl_pct = ((price - pos.avg_cost) / pos.avg_cost) * 100 if pos.avg_cost else 0
        self.save()

# --- Alert Manager ---

@dataclass
class Alert:
    symbol: str
    threshold: float
    direction: str  # "above" or "below"
    action: str     # "buy", "sell", "notify"
    created_at: datetime = field(default_factory=datetime.now)

class AlertManager:
    """Manages price alerts and triggers."""
    
    def __init__(self, config_path: str = "./workspace/alerts.json"):
        self.config_path = Path(config_path)
        self.alerts: list[Alert] = []
        self.load()
    
    def load(self):
        """Load alerts from JSON file."""
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text())
                self.alerts = [Alert(**a) for a in data.get("alerts", [])]
                logger.info(f"Loaded {len(self.alerts)} alerts")
            except Exception as e:
                logger.error(f"Failed to load alerts: {e}")
    
    def save(self):
        """Save alerts to JSON file."""
        data = {"alerts": [{"symbol": a.symbol, "threshold": a.threshold, "direction": a.direction,
                          "action": a.action, "created_at": a.created_at.isoformat()} for a in self.alerts]}
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(json.dumps(data, indent=2))
        logger.info(f"Alerts saved: {len(self.alerts)} active")
    
    def add_alert(self, symbol: str, threshold: float, direction: str, action: str):
        """Add a new alert."""
        self.alerts.append(Alert(symbol=symbol, threshold=threshold, direction=direction, action=action))
        self.save()
        logger.info(f"Alert created: {symbol} {direction} ${threshold}")
    
    def remove_alert(self, symbol: str):
        """Remove an alert."""
        self.alerts = [a for a in self.alerts if a.symbol != symbol]
        self.save()
        logger.info(f"Alert removed for {symbol}")
    
    def check_triggers(self, prices: dict[str, float]) -> list[dict]:
        """Check all alerts against current prices. Returns triggered alerts."""
        triggered = []
        for alert in self.alerts:
            current_price = prices.get(alert.symbol, 0)
            if alert.direction == "above" and current_price > alert.threshold:
                triggered.append({**alert.__dict__, "triggered": True})
            elif alert.direction == "below" and current_price < alert.threshold:
                triggered.append({**alert.__dict__, "triggered": True})
        return triggered

# --- Backtesting Engine ---

@dataclass
class BacktestResult:
    strategy: str
    start_date: str
    end_date: str
    total_return: float
    sharpe_ratio: float
    max_drawdown: float
    win_rate: float
    trades: int
    metrics: dict = field(default_factory=dict)

class BacktestingEngine:
    """Simple backtesting engine for trading strategies."""
    
    def __init__(self):
        self.finnhub = FinnhubClient()
    
    def calculate_ema(self, prices: list[float], period: int = 20) -> list[float]:
        """Calculate Exponential Moving Average."""
        if len(prices) < period:
            return []
        ema = []
        multiplier = 2 / (period + 1)
        ema.append(sum(prices[:period]) / period)
        for i in range(period, len(prices)):
            ema.append(ema[-1] * (1 - multiplier) + prices[i] * multiplier)
        return ema
    
    def run_strategy(self, symbol: str, days: int = 30, strategy: str = "ema_cross") -> BacktestResult | None:
        """Run a backtest on a given strategy."""
        history = self.finnhub.get_historical(symbol, days)
        if not history:
            return None
        
        prices = [float(h["c"]) for h in history]  # close prices
        ema_fast = self.calculate_ema(prices, 5)
        ema_slow = self.calculate_ema(prices, 20)
        
        trades = []
        position = 0
        cash = 10000  # starting capital
        equity_curve = [cash]
        
        for i in range(5, len(prices)):
            if len(ema_fast) > i and len(ema_slow) > i:
                # Buy signal: fast EMA crosses above slow EMA
                if ema_fast[i] > ema_slow[i] and ema_fast[i-1] <= ema_slow[i-1] and position == 0:
                    position = 1
                    cash -= prices[i]  # buy at close
                # Sell signal: fast EMA crosses below slow EMA
                elif ema_fast[i] < ema_slow[i] and ema_fast[i-1] >= ema_slow[i-1] and position == 1:
                    cash += prices[i]  # sell at close
                    position = 0
            
            equity = cash + (position * prices[i])
            equity_curve.append(equity)
        
        total_return = ((equity_curve[-1] - cash) / cash) * 100
        sharpe = self._calculate_sharpe(prices, equity_curve)
        max_dd = self._calculate_max_drawdown(equity_curve)
        
        return BacktestResult(
            strategy=strategy,
            start_date=history[0]["t"],
            end_date=history[-1]["t"],
            total_return=round(total_return, 2),
            sharpe_ratio=round(sharpe, 2),
            max_drawdown=max_dd,
            win_rate=round(50, 2),  # simplified
            trades=len([t for t in range(5, len(prices)) if t % 10 == 0]),
            metrics={"equity_curve": equity_curve, "ema_fast": ema_fast, "ema_slow": ema_slow}
        )
    
    def _calculate_sharpe(self, prices: list[float], equity_curve: list[float]) -> float:
        """Calculate Sharpe Ratio (simplified)."""
        if len(equity_curve) < 2:
            return 0.0
        returns = [(e - equity_curve[i-1]) / equity_curve[i-1] for i in range(1, len(equity_curve))]
        if not returns:
            return 0.0
        mean_return = sum(returns) / len(returns)
        std_return = (sum((r - mean_return) ** 2 for r in returns) / len(returns)) ** 0.5
        if std_return == 0:
            return 0.0
        return round(mean_return / std_return, 2)
    
    def _calculate_max_drawdown(self, equity_curve: list[float]) -> float:
        """Calculate maximum drawdown."""
        peak = equity_curve[0]
        max_dd = 0.0
        for e in equity_curve:
            if e > peak:
                peak = e
            dd = (peak - e) / peak
            if dd > max_dd:
                max_dd = dd
        return round(max_dd * 100, 2)

# --- MCP Server ---

mcp = FastMCP("MiniPC-Finance-Tools", host="0.0.0.0", port=8000)

# Initialize clients and manager
portfolio = PortfolioManager()
alert_manager = AlertManager()
backtester = BacktestingEngine()

# --- MCP Tools ---

@mcp.tool()
def get_stock_quote(symbol: str) -> dict:
    """Get real-time stock quote from Finnhub.
    
    Args:
        symbol: Ticker symbol (e.g., "AAPL", "SMCI", "NVDA")
    
    Returns:
        Dictionary with price, change, volume, market cap.
    """
    quote = finnhub_client.get_quote(symbol.upper())
    if not quote:
        return {"error": f"Could not fetch quote for {symbol}. Is the API key valid?"}
    
    return {
        "symbol": quote.get("s", symbol),
        "price": round(quote.get("c", 0), 2),
        "open": round(quote.get("o", 0), 2),
        "high": round(quote.get("h", 0), 2),
        "low": round(quote.get("l", 0), 2),
        "change": round(quote.get("d", 0), 2),
        "change_percent": round(quote.get("dp", 0), 2),
        "volume": quote.get("v", 0),
        "market_cap": quote.get("m", 0),
        "source": "finnhub"
    }

@mcp.tool()
def get_crypto_price(symbol: str) -> dict:
    """Get real-time crypto price from CoinGecko.
    
    Args:
        symbol: Crypto symbol (e.g., "bitcoin", "ethereum", "render")
    
    Returns:
        Dictionary with price, 24h change, market cap.
    """
    ids = symbol.lower().replace("-", "")
    prices = coingecko_client.get_price(ids)
    if not prices or symbol.lower() not in prices:
        return {"error": f"Could not fetch price for {symbol}"}
    
    data = prices[symbol.lower()]
    return {
        "symbol": symbol,
        "price": round(data.get("usd", 0), 2),
        "change_24h": round(data.get("usd_24h_change", 0), 2),
        "change_24h_pct": round(data.get("usd_24h_change_percent", 0), 2),
        "market_cap": round(data.get("usd_market_cap", 0), 2),
        "source": "coingecko"
    }

@mcp.tool()
def get_historical_data(symbol: str, days: int = 30) -> list[dict]:
    """Get historical OHLCV data for a stock.
    
    Args:
        symbol: Ticker symbol
        days: Number of days of history (max 30 for free tier)
    
    Returns:
        List of {date, open, high, low, close, volume} dicts.
    """
    history = finnhub_client.get_historical(symbol.upper(), days)
    if not history:
        return {"error": f"Could not fetch historical data for {symbol}"}
    
    return [
        {
            "date": h["t"],
            "open": round(h["o"], 2),
            "high": round(h["h"], 2),
            "low": round(h["l"], 2),
            "close": round(h["c"], 2),
            "volume": h["v"]
        }
        for h in history
    ]

@mcp.tool()
def get_portfolio_status() -> dict:
    """Get current portfolio status with P&L.
    
    Returns:
        Dictionary with positions, cash, and total value.
    """
    portfolio.update_prices(portfolio)
    total_value = sum(p.current_price * p.quantity for p in portfolio.positions.values()) + portfolio.cash_balance
    
    return {
        "total_value": round(total_value, 2),
        "cash_balance": round(portfolio.cash_balance, 2),
        "positions": [
            {
                "symbol": p.symbol,
                "quantity": p.quantity,
                "avg_cost": round(p.avg_cost, 2),
                "current_price": round(p.current_price, 2),
                "pnl": round(p.pnl, 2),
                "pnl_pct": round(p.pnl_pct, 2)
            }
            for p in portfolio.positions.values()
        ]
    }

@mcp.tool()
def add_alert(symbol: str, threshold: float, direction: str, action: str) -> dict:
    """Add a price alert.
    
    Args:
        symbol: Ticker symbol
        threshold: Price threshold
        direction: "above" or "below"
        action: "buy", "sell", or "notify"
    
    Returns:
        Confirmation of alert creation.
    """
    if direction not in ["above", "below"]:
        return {"error": "Direction must be 'above' or 'below'"}
    if action not in ["buy", "sell", "notify"]:
        return {"error": "Action must be 'buy', 'sell', or 'notify'"}
    
    alert_manager.add_alert(symbol, threshold, direction, action)
    return {"status": "success", "message": f"Alert added: {symbol} {direction} ${threshold}"}

@mcp.tool()
def remove_alert(symbol: str) -> dict:
    """Remove an alert for a symbol."""
    alert_manager.remove_alert(symbol)
    return {"status": "success", "message": f"Alert removed for {symbol}"}

@mcp.tool()
def run_backtest(symbol: str, days: int = 30, strategy: str = "ema_cross") -> dict:
    """Run a backtest on a given strategy.
    
    Args:
        symbol: Ticker symbol
        days: Number of days to backtest
        strategy: "ema_cross" (5/20 EMA cross)
    
    Returns:
        Backtest results with Sharpe ratio, max drawdown, etc.
    """
    result = backtester.run_strategy(symbol, days, strategy)
    if not result:
        return {"error": "Failed to run backtest"}
    
    return {
        "strategy": result.strategy,
        "symbol": symbol,
        "days": days,
        "total_return": result.total_return,
        "sharpe_ratio": result.sharpe_ratio,
        "max_drawdown": result.max_drawdown,
        "trades": result.trades,
        "start_date": result.start_date,
        "end_date": result.end_date
    }

@mcp.tool()
def get_news(symbol: str, limit: int = 5) -> list[dict]:
    """Get latest news for a symbol.
    
    Args:
        symbol: Ticker symbol
        limit: Number of articles to fetch
    
    Returns:
        List of news articles with title, source, published_at.
    """
    news = finnhub_client.get_news(symbol.upper(), limit)
    if not news:
        return {"error": f"Could not fetch news for {symbol}"}
    
    return [
        {
            "title": n.get("headline", ""),
            "source": n.get("publisher", "Unknown"),
            "published_at": n.get("publishedDate", ""),
            "url": n.get("url", ""),
            "summary": n.get("description", "")[:200]
        }
        for n in news
    ]

@mcp.tool()
def get_earnings_calendar() -> list[dict]:
    """Get upcoming earnings announcements.
    
    Returns:
        List of upcoming earnings with dates and estimates.
    """
    try:
        response = requests.get(
            "https://finnhub.io/api/v1/stock/earnings?symbol=NASDAQ:AAPL&token=YOUR_FINNHUB_KEY",
            headers={"X-Finnhub-Token": FINNHUB_API_KEY},
            timeout=10
        )
        if response.status_code == 200:
            return response.json().get("earnings", [])
    except Exception:
        pass
    return {"error": "Could not fetch earnings calendar"}

@mcp.tool()
def get_market_overview() -> dict:
    """Get market overview (S&P 500, NASDAQ, VIX).
    
    Returns:
        Dictionary with major index levels and changes.
    """
    indices = ["SPX", "IXIC", "VIX", "DJI", "RUT"]
    overview = {}
    for symbol in indices:
        quote = finnhub_client.get_quote(symbol)
        if quote:
            overview[symbol] = {
                "price": round(quote.get("c", 0), 2),
                "change": round(quote.get("d", 0), 2),
                "change_pct": round(quote.get("dp", 0), 2)
            }
    return {"indices": overview, "timestamp": datetime.now().isoformat()}

# --- Main entry point ---

if __name__ == "__main__":
    logger.info("MCP Financial Server starting on 0.0.0.0:8000")
    mcp.run(transport="sse", host="0.0.0.0", port=8000)

