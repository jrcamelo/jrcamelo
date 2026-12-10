"""Generate light and dark GitHub activity cards from aggregate GraphQL data."""

import calendar
import json
import os
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PROFILE_QUERY = """
query Profile($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    createdAt
    repositories(privacy: PUBLIC, ownerAffiliations: [OWNER]) { totalCount }
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount contributionLevel } }
      }
    }
  }
}
"""
LEVELS = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")
MIN_YEARLY_COMMITS = 50
PALETTES = {
    "light": ("#ffffff", "#f2f6fa", "#d5dfe8", "#172b3d", "#4c6275",
              ("#e6eef4", "#b6e7e0", "#73cbbe", "#28a293", "#087d70")),
    "dark": ("#111a24", "#182633", "#2d4253", "#edf6fe", "#a3bacb",
             ("#253745", "#205950", "#247d70", "#36a894", "#65d7bf")),
}


def graphql(token, query, **variables):
    request = Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-activity-card",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as error:
        raise SystemExit(f"GitHub GraphQL returned HTTP {error.code}.") from None
    except URLError:
        raise SystemExit("Could not reach GitHub GraphQL.") from None
    if result.get("errors") or not result.get("data", {}).get("user"):
        messages = [error["message"] for error in result.get("errors", [])]
        raise SystemExit("GitHub GraphQL: " + ("; ".join(messages) or "User not found."))
    return result["data"]["user"]


def midnight(day):
    return datetime.combine(day, time.min, tzinfo=timezone.utc)


def github_time(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def fetch_metrics(token, login, now):
    first_day = now.date() - timedelta(days=364)
    profile = graphql(token, PROFILE_QUERY, login=login,
                      **{"from": github_time(midnight(first_day)), "to": github_time(now)})
    created = datetime.fromisoformat(profile["createdAt"])
    activity = profile["contributionsCollection"]
    daily = {
        date.fromisoformat(day["date"]): day
        for week in activity["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    }

    yearly_fields = []
    for year in range(created.year, now.year + 1):
        start = max(created, midnight(date(year, 1, 1)))
        end = now if year == now.year else midnight(date(year + 1, 1, 1)) - timedelta(seconds=1)
        yearly_fields.append(
            f'y{year}: contributionsCollection(from: "{github_time(start)}", '
            f'to: "{github_time(end)}") {{ totalCommitContributions '
            'contributionCalendar { totalContributions } }'
        )
    history_query = "query History($login: String!) { user(login: $login) { "
    history_query += "\n".join(yearly_fields) + " } }"
    history = graphql(token, history_query, login=login)
    yearly = {
        year: history[f"y{year}"] for year in range(created.year, now.year + 1)
    }

    daily = {day: entry for day, entry in daily.items() if first_day <= day <= now.date()}
    rolling_total = activity["contributionCalendar"]["totalContributions"]
    if sum(entry["contributionCount"] for entry in daily.values()) != rolling_total:
        raise SystemExit("The daily calendar and the reported contribution total differ.")
    stats = [
        ("Lifetime contributions", sum(
            entry["contributionCalendar"]["totalContributions"] for entry in yearly.values()
        )),
        ("Contributions", rolling_total),
        ("Active days", sum(entry["contributionCount"] > 0 for entry in daily.values())),
        ("Commit contributions", activity["totalCommitContributions"]),
        ("Pull requests", activity["totalPullRequestContributions"]),
        ("PR reviews", activity["totalPullRequestReviewContributions"]),
        ("Public repositories", profile["repositories"]["totalCount"]),
        ("Member since", str(created.year)),
    ]
    shown_years = {
        year: entry["contributionCalendar"]["totalContributions"]
        for year, entry in yearly.items()
        if entry["totalCommitContributions"] >= MIN_YEARLY_COMMITS
    }
    return [(caption, value) for caption, value in stats if value != 0], daily, shown_years


def render(stats, daily, yearly, today, theme):
    background, tile, border, ink, muted, heat = PALETTES[theme]
    stats_rows = (len(stats) + 3) // 4
    offset_y = (stats_rows - 2) * 70
    history_rows = (len(yearly) + 9) // 10
    height = (412 + history_rows * 98 if yearly else 403) + offset_y
    description = "Contribution totals and a 365-day heatmap"
    if yearly:
        description += ", with contributions by year"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 {height}" '
        'width="960" role="img" aria-labelledby="title description">',
        '<title id="title">GitHub activity</title>',
        f'<desc id="description">{description}.</desc>',
        '<g font-family="system-ui, Segoe UI, sans-serif">',
    ]

    def rect(x, y, width, height, fill, radius=0, stroke="none"):
        parts.append(
            f'<rect x="{x}" y="{y}" width="{width}" height="{height}" '
            f'rx="{radius}" fill="{fill}" stroke="{stroke}"/>'
        )

    def label(x, y, value, size, color=muted, weight=400, anchor="start"):
        parts.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
            f'font-weight="{weight}" text-anchor="{anchor}">{value}</text>'
        )

    rect(1, 1, 958, height - 2, background, 16, border)
    rect(32, 28, 5, 48, heat[-1], 2)
    label(50, 51, "GitHub activity", 27, ink, 700)
    label(50, 74, "Activity totals cover the last 365 days where applicable", 14)

    for i, (caption, value) in enumerate(stats):
        row, column = divmod(i, 4)
        row_size = min(4, len(stats) - row * 4)
        width = (896 - 8 * (row_size - 1)) / row_size
        x, y = 32 + (width + 8) * column, 93 + 70 * row
        rect(x, y, width, 62, tile, 8)
        label(x + 14, y + 28, f"{value:,}" if isinstance(value, int) else value, 22, ink, 700)
        label(x + 14, y + 49, caption, 13)

    label(32, 257 + offset_y, "Contribution calendar", 17, ink, 650)
    first = today - timedelta(days=364)
    sunday = first - timedelta(days=(first.weekday() + 1) % 7)
    last_label_column = -3
    for offset in range(365):
        day = first + timedelta(days=offset)
        column, row = divmod((day - sunday).days, 7)
        x = 32 + 17 * column
        if day.day == 1 and column - last_label_column >= 3:
            label(x, 279 + offset_y, calendar.month_abbr[day.month], 11)
            last_label_column = column
        entry = daily.get(day)
        if entry is not None:
            rect(x, 289 + offset_y + 13 * row, 13, 10,
                 heat[LEVELS.index(entry["contributionLevel"])], 2)

    if yearly:
        label(32, 400 + offset_y,
              f"Contributions by calendar year · {MIN_YEARLY_COMMITS}+ commits", 17, ink, 650)
    peak = max(yearly.values(), default=1)
    for i, (year, total) in enumerate(yearly.items()):
        row, column = divmod(i, 10)
        x, baseline = 77 + 89 * column, 479 + offset_y + 98 * row
        bar = round(48 * total / peak, 1)
        label(x, baseline - bar - 5, f"{total:,}", 11, ink, 600, "middle")
        rect(x - 21, baseline - bar, 42, bar, heat[-1], 2)
        label(x, baseline + 17, year, 12, muted, 400, "middle")

    parts.append("</g></svg>")
    return "\n".join(parts) + "\n"


def main():
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        raise SystemExit("GITHUB_TOKEN is required.")
    login = os.environ.get("PROFILE_LOGIN", "jrcamelo")
    now = datetime.now(timezone.utc)
    metrics = fetch_metrics(token, login, now)
    cards = {theme: render(*metrics, now.date(), theme) for theme in PALETTES}
    assets = ROOT / "assets"
    assets.mkdir(exist_ok=True)
    for theme, svg in cards.items():
        (assets / f"activity-{theme}.svg").write_text(svg, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
