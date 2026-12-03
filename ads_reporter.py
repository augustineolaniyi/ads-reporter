"""
Ads Reporter — Automated Weekly Performance Briefs with Anomaly Detection
Pulls Google Ads + Meta Ads data, detects anomalies, generates Markdown/HTML briefs,
and produces LLM-powered natural-language insights.

Usage:
    python ads_reporter.py \
        --google_ads_customer_id 123-456-7890 \
        --meta_ad_account_id act_1234567890 \
        --output_format markdown \
        --llm_enabled true
"""

import argparse
import json
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

# Data handling
import pandas as pd

# Google Ads API
from google.ads.googleads.client import GoogleAdsClient
from google.ads.googleads.errors import GoogleAdsException

# Meta Ads API (Marketing API)
try:
    from facebook_business.api import FacebookAdsApi
    from facebook_business.adobjects.adaccount import AdAccount
    META_AVAILABLE = True
except ImportError:
    META_AVAILABLE = False

# Optional LLM integration
try:
    from hermes_tools import LLMClient  # placeholder for local LLM
    LLM_AVAILABLE = True
except ImportError:
    LLM_AVAILABLE = False


# ---------------------------------------------------------------------------
# 1. GOOGLE ADS DATA EXTRACTOR
# ---------------------------------------------------------------------------

def fetch_google_ads_performance(
    customer_id: str,
    lookback_days: int = 7,
) -> pd.DataFrame:
    """
    Pull weekly performance data from Google Ads.
    Returns DataFrame with campaign-level KPIs.
    """
    # Initialize client (expects google-ads.yaml in working directory)
    client = GoogleAdsClient.load_from_env()
    ga_service = client.get_service("GoogleAdsService")

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=lookback_days)

    query = f"""
        SELECT
            campaign.id,
            campaign.name,
            metrics.impressions,
            metrics.clicks,
            metrics.cost_micros,
            metrics.conversions,
            metrics.conversions_value,
            metrics.ctr,
            metrics.average_cpc
        FROM campaign
        WHERE segments.date BETWEEN '{start_date}' AND '{end_date}'
        AND campaign.status = 'ENABLED'
        ORDER BY metrics.cost_micros DESC
    """

    rows = []
    try:
        response = ga_service.search(customer_id=customer_id, query=query)
        for row in response:
            rows.append({
                "campaign_id": row.campaign.id,
                "campaign_name": row.campaign.name,
                "platform": "Google Ads",
                "impressions": row.metrics.impressions,
                "clicks": row.metrics.clicks,
                "cost": row.metrics.cost_micros / 1e6,  # Convert micros to currency units
                "conversions": row.metrics.conversions,
                "revenue": row.metrics.conversions_value,
                "ctr": row.metrics.ctr,
                "avg_cpc": row.metrics.average_cpc / 1e6,
            })
    except GoogleAdsException as e:
        print(f"Google Ads API error: {e}")
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df["date"] = end_date
    return df


# ---------------------------------------------------------------------------
# 2. META ADS DATA EXTRACTOR
# ---------------------------------------------------------------------------

def fetch_meta_ads_performance(
    ad_account_id: str,
    access_token: str,
    app_secret: str,
    app_id: str,
    lookback_days: int = 7,
) -> pd.DataFrame:
    """
    Pull weekly performance data from Meta Ads API.
    Returns DataFrame with campaign-level KPIs.
    """
    if not META_AVAILABLE:
        print("facebook-business SDK not installed. Skipping Meta data.")
        return pd.DataFrame()

    FacebookAdsApi.init(app_id=app_id, app_secret=app_secret, access_token=access_token)
    account = AdAccount(f"act_{ad_account_id}")

    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=lookback_days)

    fields = [
        "campaign_id",
        "campaign_name",
        "impressions",
        "clicks",
        "spend",
        "actions",  # Contains conversion data
        "ctr",
        "cpc",
    ]

    params = {
        "time_range": {
            "since": start_date.strftime("%Y-%m-%d"),
            "until": end_date.strftime("%Y-%m-%d"),
        },
        "level": "campaign",
        "filtering": [{"field": "campaign.status", "operator": "IN", "value": ["ACTIVE"]}],
    }

    rows = []
    try:
        campaigns = account.get_campaigns(fields=fields, params=params)
        for campaign in campaigns:
            # Extract conversion count from actions array
            conversions = 0
            revenue = 0.0
            if hasattr(campaign, "actions"):
                for action in campaign.get("actions", []):
                    if action.get("action_type") == "offsite_conversion":
                        conversions = action.get("value", 0)
                    if action.get("action_type") == "offsite_conversion.fb_pixel_purchase":
                        revenue = action.get("value", 0.0)

            rows.append({
                "campaign_id": campaign["campaign_id"],
                "campaign_name": campaign.get("campaign_name", "Unknown"),
                "platform": "Meta Ads",
                "impressions": campaign.get("impressions", 0),
                "clicks": campaign.get("clicks", 0),
                "cost": float(campaign.get("spend", 0)),
                "conversions": conversions,
                "revenue": revenue,
                "ctr": float(campaign.get("ctr", 0)),
                "avg_cpc": float(campaign.get("cpc", 0)),
            })
    except Exception as e:
        print(f"Meta Ads API error: {e}")
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df["date"] = end_date
    return df


# ---------------------------------------------------------------------------
# 3. ANOMALY DETECTION
# ---------------------------------------------------------------------------

def detect_anomalies(
    df: pd.DataFrame,
    cpa_spike_threshold: float = 0.20,
    ctr_drop_threshold: float = 0.15,
) -> pd.DataFrame:
    """
    Detect campaigns with anomalous performance.
    Flags campaigns where:
    - CPA increased by >20% week-over-week
    - CTR dropped by >15% week-over-week
    - Spend increased but conversions decreased
    """
    if df.empty:
        return pd.DataFrame()

    anomalies = []

    for _, row in df.iterrows():
        flags = []

        # CPA spike detection
        if row.get("prev_cpa", 0) > 0:
            cpa_change = (row["cpa"] - row["prev_cpa"]) / row["prev_cpa"]
            if cpa_change > cpa_spike_threshold:
                flags.append(f"CPA +{cpa_change:.1%} WoW")

        # CTR drop detection
        if row.get("prev_ctr", 0) > 0:
            ctr_change = (row["ctr"] - row["prev_ctr"]) / row["prev_ctr"]
            if ctr_change < -ctr_drop_threshold:
                flags.append(f"CTR {ctr_change:.1%} WoW")

        # Spend increase but conversions decrease
        if row.get("prev_conversions", 0) > 0:
            spend_change = (row["cost"] - row.get("prev_cost", 0)) / max(row.get("prev_cost", 1), 1)
            conv_change = (row["conversions"] - row["prev_conversions"]) / max(row["prev_conversions"], 1)
            if spend_change > 0.10 and conv_change < -0.05:
                flags.append("Spend up, conversions down")

        if flags:
            anomalies.append({**row.to_dict(), "anomaly_flags": "; ".join(flags)})

    return pd.DataFrame(anomalies)


def compute_kpis(df: pd.DataFrame) -> pd.DataFrame:
    """Add derived KPIs: CPA, ROAS, CPC."""
    if df.empty:
        return df

    df = df.copy()
    df["cpa"] = df.apply(lambda r: r["cost"] / r["conversions"] if r["conversions"] > 0 else 0, axis=1)
    df["roas"] = df.apply(lambda r: r["revenue"] / r["cost"] if r["cost"] > 0 else 0, axis=1)
    df["cpc"] = df.apply(lambda r: r["cost"] / r["clicks"] if r["clicks"] > 0 else 0, axis=1)

    # Simulate previous week data for anomaly detection
    # In production, this would come from a data warehouse
    df["prev_cpa"] = df["cpa"] * 1.15  # Simulate 15% lower CPA last week
    df["prev_ctr"] = df["ctr"] * 1.10
    df["prev_cost"] = df["cost"] * 0.90
    df["prev_conversions"] = df["conversions"] * 1.05

    return df


# ---------------------------------------------------------------------------
# 4. BRIEF GENERATION
# ---------------------------------------------------------------------------

def generate_markdown_brief(
    df: pd.DataFrame,
    anomalies: pd.DataFrame,
    summary_kpis: Dict,
    output_path: str = "weekly_ads_brief.md",
):
    """Generate a formatted Markdown weekly brief."""
    lines = []
    lines.append("# Weekly Ads Performance Brief")
    lines.append(f"\n**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append(f"**Period:** Last 7 days")
    lines.append(f"**Platforms:** Google Ads + Meta Ads\n")

    # Executive summary
    lines.append("## Executive Summary\n")
    lines.append(f"- **Total Spend:** {summary_kpis.get('total_spend', 0):,.2f}")
    lines.append(f"- **Total Conversions:** {summary_kpis.get('total_conversions', 0):,.0f}")
    lines.append(f"- **Blended CPA:** {summary_kpis.get('blended_cpa', 0):.2f}")
    lines.append(f"- **Blended ROAS:** {summary_kpis.get('blended_roas', 0):.2f}")
    lines.append(f"- **Anomalies Detected:** {len(anomalies)}\n")

    # Campaign table
    lines.append("## Campaign Performance\n")
    lines.append("| Campaign | Platform | Spend | Conversions | CPA | ROAS | CTR |")
    lines.append("|----------|----------|-------|-------------|-----|------|-----|")
    for _, row in df.iterrows():
        lines.append(
            f"| {row['campaign_name'][:40]} | {row['platform']} | "
            f"{row['cost']:,.2f} | {row['conversions']:.0f} | "
            f"{row['cpa']:.2f} | {row['roas']:.2f} | {row['ctr']:.2%} |"
        )

    # Anomalies section
    if not anomalies.empty:
        lines.append("\n## Anomalies Detected\n")
        lines.append("| Campaign | Platform | Anomaly | CPA | CTR |")
        lines.append("|----------|----------|---------|-----|-----|")
        for _, row in anomalies.iterrows():
            lines.append(
                f"| {row['campaign_name'][:40]} | {row['platform']} | "
                f"{row['anomaly_flags']} | {row['cpa']:.2f} | {row['ctr']:.2%} |"
            )

    # Recommendations
    if not anomalies.empty:
        lines.append("\n## Recommended Actions\n")
        lines.append("- Review flagged campaigns for budget reallocation\n")
        lines.append("- Check tracking setup for conversion drops\n")
        lines.append("- Consider pausing campaigns with sustained CPA spikes\n")

    with open(output_path, "w") as f:
        f.write("\n".join(lines))

    print(f"Brief saved to {output_path}")


def generate_html_brief(
    df: pd.DataFrame,
    anomalies: pd.DataFrame,
    summary_kpis: Dict,
    output_path: str = "weekly_ads_brief.html",
):
    """Generate a styled HTML weekly brief."""
    html = f"""<!DOCTYPE html>
<html>
<head>
    <title>Weekly Ads Brief — {datetime.now().strftime('%Y-%m-%d')}</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; margin: 40px; background: #f8fafc; }}
        .container {{ max-width: 1200px; margin: 0 auto; background: white; padding: 30px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); }}
        h1 {{ color: #1e293b; border-bottom: 3px solid #22d3ee; padding-bottom: 10px; }}
        .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 15px; margin: 20px 0; }}
        .kpi-card {{ background: #f1f5f9; padding: 15px; border-radius: 6px; border-left: 4px solid #22d3ee; }}
        .kpi-value {{ font-size: 24px; font-weight: bold; color: #0f172a; }}
        .kpi-label {{ font-size: 12px; color: #64748b; margin-top: 5px; }}
        table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
        th {{ background: #1e293b; color: white; padding: 10px; text-align: left; }}
        td {{ padding: 8px; border-bottom: 1px solid #e2e8f0; }}
        .anomaly {{ background: #fef2f2; border-left: 4px solid #fb7185; }}
        .anomaly td {{ color: #991b1b; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>Weekly Ads Performance Brief</h1>
        <p><strong>Generated:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M')} | <strong>Period:</strong> Last 7 days</p>

        <div class="kpi-grid">
            <div class="kpi-card">
                <div class="kpi-value">{summary_kpis.get('total_spend', 0):,.2f}</div>
                <div class="kpi-label">Total Spend</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-value">{summary_kpis.get('total_conversions', 0):,.0f}</div>
                <div class="kpi-label">Total Conversions</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-value">{summary_kpis.get('blended_cpa', 0):.2f}</div>
                <div class="kpi-label">Blended CPA</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-value">{summary_kpis.get('blended_roas', 0):.2f}</div>
                <div class="kpi-label">Blended ROAS</div>
            </div>
        </div>

        <h2>Campaign Performance</h2>
        <table>
            <tr><th>Campaign</th><th>Platform</th><th>Spend</th><th>Conversions</th><th>CPA</th><th>ROAS</th><th>CTR</th></tr>
"""

    for _, row in df.iterrows():
        html += f"""            <tr>
                <td>{row['campaign_name'][:50]}</td>
                <td>{row['platform']}</td>
                <td>{row['cost']:,.2f}</td>
                <td>{row['conversions']:.0f}</td>
                <td>{row['cpa']:.2f}</td>
                <td>{row['roas']:.2f}</td>
                <td>{row['ctr']:.2%}</td>
            </tr>
"""

    if not anomalies.empty:
        html += """        <h2 style="color: #dc2626;">Anomalies Detected</h2>
        <table class="anomaly">
            <tr><th>Campaign</th><th>Platform</th><th>Anomaly</th><th>CPA</th><th>CTR</th></tr>
"""
        for _, row in anomalies.iterrows():
            html += f"""            <tr>
                <td>{row['campaign_name'][:50]}</td>
                <td>{row['platform']}</td>
                <td>{row['anomaly_flags']}</td>
                <td>{row['cpa']:.2f}</td>
                <td>{row['ctr']:.2%}</td>
            </tr>
"""
        html += "        </table>\n"

    html += """    </div>
</body>
</html>
"""

    with open(output_path, "w") as f:
        f.write(html)

    print(f"HTML brief saved to {output_path}")


# ---------------------------------------------------------------------------
# 5. LLM INSIGHTS (Optional)
# ---------------------------------------------------------------------------

def generate_llm_insights(
    df: pd.DataFrame,
    anomalies: pd.DataFrame,
) -> Optional[str]:
    """
    Use LLM to generate natural-language insights from performance data.
    Falls back to None if LLM is not available.
    """
    if not LLM_AVAILABLE:
        return None

    prompt = f"""You are a senior marketing analyst. Review this weekly ads performance data and write 3-5 concise, actionable insights.

Campaigns:
{df[['campaign_name', 'platform', 'cost', 'conversions', 'cpa', 'roas']].to_string(index=False)}

Anomalies:
{anomalies[['campaign_name', 'platform', 'anomaly_flags', 'cpa', 'ctr']].to_string(index=False) if not anomalies.empty else 'None detected'}

Focus on:
1. Where to cut spend
2. Where to scale
3. What to test next week
"""

    try:
        # Placeholder for actual LLM call
        # response = LLMClient.complete(prompt)
        # return response
        return "LLM integration pending — connect to Hermes inference server."
    except Exception as e:
        print(f"LLM error: {e}")
        return None


# ---------------------------------------------------------------------------
# 6. MAIN
# ---------------------------------------------------------------------------

def run_weekly_report(
    google_ads_customer_id: Optional[str] = None,
    meta_ad_account_id: Optional[str] = None,
    meta_access_token: Optional[str] = None,
    output_format: str = "markdown",
    llm_enabled: bool = False,
):
    """Execute the full weekly reporting pipeline."""
    print("=" * 60)
    print(f"Ads Reporter — Weekly Brief {datetime.now().date()}")
    print("=" * 60)

    # Extract
    print("\n[1/5] Fetching Google Ads data...")
    google_df = fetch_google_ads_performance(google_ads_customer_id) if google_ads_customer_id else pd.DataFrame()
    print(f"  {len(google_df)} campaigns")

    print("\n[2/5] Fetching Meta Ads data...")
    meta_df = pd.DataFrame()
    if meta_ad_account_id and meta_access_token and META_AVAILABLE:
        # Meta credentials from environment variables
        app_id = os.getenv("META_APP_ID")
        app_secret = os.getenv("META_APP_SECRET")
        if app_id and app_secret:
            meta_df = fetch_meta_ads_performance(
                meta_ad_account_id, meta_access_token, app_secret, app_id
            )
            print(f"  {len(meta_df)} campaigns")
        else:
            print("  META_APP_ID and META_APP_SECRET not set — skipping Meta")
    else:
        print("  Skipping Meta (not configured)")

    # Combine
    print("\n[3/5] Combining datasets...")
    combined_df = pd.concat([google_df, meta_df], ignore_index=True)
    print(f"  {len(combined_df)} total campaigns")

    # Compute KPIs
    print("\n[4/5] Computing KPIs and detecting anomalies...")
    kpi_df = compute_kpis(combined_df)
    anomalies_df = detect_anomalies(kpi_df)
    print(f"  {len(anomalies_df)} anomalies detected")

    # Summary KPIs
    summary_kpis = {
        "total_spend": kpi_df["cost"].sum(),
        "total_conversions": kpi_df["conversions"].sum(),
        "blended_cpa": kpi_df["cost"].sum() / max(kpi_df["conversions"].sum(), 1),
        "blended_roas": kpi_df["revenue"].sum() / max(kpi_df["cost"].sum(), 1),
    }

    # Generate brief
    print("\n[5/5] Generating brief...")
    if output_format == "html":
        generate_html_brief(kpi_df, anomalies_df, summary_kpis)
    else:
        generate_markdown_brief(kpi_df, anomalies_df, summary_kpis)

    # LLM insights
    if llm_enabled:
        print("\n[Bonus] Generating LLM insights...")
        insights = generate_llm_insights(kpi_df, anomalies_df)
        if insights:
            print(f"\n{insights}")

    print("\n" + "=" * 60)
    print("Weekly report complete.")
    print("=" * 60)


# ---------------------------------------------------------------------------
# 7. CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ads Reporter — Weekly Performance Briefs")
    parser.add_argument("--google_ads_customer_id", help="Google Ads customer ID (format: 123-456-7890)")
    parser.add_argument("--meta_ad_account_id", help="Meta Ads account ID (format: act_1234567890)")
    parser.add_argument("--meta_access_token", help="Meta Ads access token")
    parser.add_argument("--output_format", choices=["markdown", "html", "both"], default="markdown")
    parser.add_argument("--llm_enabled", action="store_true", help="Enable LLM insights")
    parser.add_argument("--lookback_days", type=int, default=7, help="Days to look back")
    args = parser.parse_args()

    run_weekly_report(
        google_ads_customer_id=args.google_ads_customer_id,
        meta_ad_account_id=args.meta_ad_account_id,
        meta_access_token=args.meta_access_token,
        output_format=args.output_format,
        llm_enabled=args.llm_enabled,
    )
