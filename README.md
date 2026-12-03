# Google Ads Performance Reporter

## Automated Weekly Performance Briefs with Anomaly Detection

Python script that pulls Google Ads performance data via the Google Ads API, applies CPA/ROAS guardrails and generates automated weekly performance briefs with flagged anomalies and optimization recommendations.

---

## The Problem

Performance marketing teams spend 5–10 hours every week building the same report: pulling data from Google Ads, copying metrics into a spreadsheet, comparing to last period, flagging what moved and writing a few bullets.

The report is useful. The process is not.

This script automates the entire cycle: data pull, variance detection, guardrail checking, brief generation and distribution.

---

## What It Does

| Step | Function |
|---|---|
| Pull | Queries Google Ads API for campaign, ad group and keyword metrics over the report period |
| Normalize | Applies consistent naming, maps campaign types, calculates derived metrics (CTR, CPA, ROAS) |
| Detect anomalies | Flags metrics that moved outside expected variance bands vs. the prior period |
| Check guardrails | Compares CPA and ROAS against pre-set ceilings/floors; flags breaches |
| Generate brief | Produces a formatted Markdown brief with summary, anomaly table and recommendations |
| Distribute | Sends via Slack webhook, email or writes to a shared location |

---

## Brief Output Format

```markdown
# Google Ads Weekly Brief — Week of 2025-10-27

## Summary
- Spend: $52,400 (↑ 8.3% vs. prior week)
- Conversions: 312 (↓ 4.1%)
- CPA: $168 (↑ 12.8% — ABOVE $150 ceiling)
- ROAS: 2.1x (↓ 0.3x)

## Anomalies Detected

| Campaign | Metric | Value | Prior | Variance | Status |
|---|---|---|---|---|---|
| Motor Search - Generic | CPA | $198 | $142 | +39.4% | BREACH |
| Motor Search - Brand | CPA | $45 | $48 | -6.3% | OK |
| Travel Display - Retargeting | ROAS | 0.8x | 2.1x | -61.9% | BREACH |

## Recommendations
1. **Motor Search - Generic:** CPA 39% above ceiling. Review keyword expansion from last Tuesday — likely pulled in lower-intent terms. Pause the 12 new keywords added Oct 22 and monitor 48 hours.
2. **Travel Display - Retargeting:** ROAS collapsed to 0.8x. Check audience pool size — retargeting pool may have saturated. Expand to lookalike audience or refresh creative.

## Guardrail Status
- CPA ceiling ($150): 1 of 3 active campaigns in breach
- ROAS floor (1.5x): 1 of 3 active campaigns in breach
```

---

## Tech Stack

- **Language:** Python 3.9+
- **API:** google-ads library (official Google Ads Python client)
- **Query:** GAQL (Google Ads Query Language) for flexible metric extraction
- **Anomaly detection:** Statistical thresholding (z-score or configurable variance band)
- **Output:** Markdown, Slack webhook, email via SMTP or Gmail API
- **Scheduling:** cron or Airflow — runs Monday 6AM, delivers by 7AM

---

## Key Design Decisions

**Why Python over Sheets connector?** The Google Ads Sheets connector is convenient for ad-hoc pulls but doesn't support anomaly detection, guardrail checks or formatted briefs. A script gives full control over the logic and output format.

**Why GAQL over the report builder?** GAQL lets you pull exactly the fields you need in one query. The report builder returns fixed templates that include irrelevant fields and exclude the ones you actually need for analysis.

**Why Markdown brief instead of dashboard?** Dashboards are great for exploration. Weekly briefs are for consumption — someone reads them in 3 minutes and acts. Markdown is readable anywhere, version-controllable, and can be posted to Slack, Notion or email without formatting headaches.

---

## Guardrail Configuration

```yaml
# guardrails.yaml
campaigns:
  - name: "Motor Search - Generic"
    type: search
    cpa_ceiling: 150
    roas_floor: 1.5
    variance_band: 0.25  # flag if metric moves >25% vs prior period

  - name: "Motor Search - Brand"
    type: search
    cpa_ceiling: 80
    roas_floor: 3.0
    variance_band: 0.20

  - name: "Travel Display - Retargeting"
    type: display
    cpa_ceiling: 60
    roas_floor: 2.0
    variance_band: 0.30
```

---

## Repo Structure

```
scripts/ads-reporter/
├── google_ads_client.py   # Auth + API client setup
├── query_builder.py       # GAQL query construction
├── anomaly_detector.py    # Variance detection logic
├── guardrail_checker.py   # CPA/ROAS ceiling checks
├── brief_generator.py     # Markdown brief assembly
├── notifier.py            # Slack / email distribution
├── config.yaml            # Customer ID, guardrails, schedule
├── requirements.txt
├── main.py                # Entry point
└── README.md
```

---

## Status

**Production — used internally for weekly performance reporting across Motor & Travel Insurance and fintech client accounts at Webcoupers Consulting.**

*Interested in the script or adapting it for your Google Ads reporting? Reach out.*

---

## Related

- [GA4 to BigQuery Pipeline →](./../ga4-pipeline)
- [Verun ADX — Autonomous Ad Intelligence →](./../verun-adx)
