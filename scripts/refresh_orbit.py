"""Render a pixel snake using abotang's public GitHub calendar and attributed commits."""

import argparse
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from time import sleep
from urllib.error import URLError
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


URL = 'https://github.com/users/abotang/contributions'
OUTPUT = Path(__file__).resolve().parents[1] / 'assets' / 'contributions-orbit.svg'
COLORS = ['#213452', '#6f9cef', '#a099ff', '#ff8a87', '#ffce72']


class Calendar(HTMLParser):
    def __init__(self):
        super().__init__()
        self.days = {}

    def handle_starttag(self, tag, attrs):
        if tag != 'td':
            return
        attrs = dict(attrs)
        if 'data-date' in attrs and 'data-level' in attrs:
            day = date.fromisoformat(attrs['data-date'])
            level = int(attrs['data-level'])
            if level not in range(5) or day in self.days:
                raise ValueError(f'Unexpected calendar cell for {day}')
            self.days[day] = level


def read_calendar(html):
    calendar = Calendar()
    calendar.feed(html)
    calendar.close()
    days = dict(sorted(calendar.days.items()))
    if not 350 <= len(days) <= 378:
        raise ValueError(f'Incomplete GitHub calendar: {len(days)} days')
    if (max(days) - min(days)).days + 1 != len(days):
        raise ValueError('GitHub calendar contains missing days')
    return days


def fetch_calendar():
    request = Request(URL, headers={'User-Agent': 'abotang-contribution-orbit', 'Accept': 'text/html'})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                days = read_calendar(response.read().decode('utf-8'))
            today = datetime.now(timezone.utc).date()
            if not today - timedelta(days=1) <= max(days) <= today + timedelta(days=1):
                raise ValueError('GitHub returned an outdated calendar')
            return days
        except (URLError, TimeoutError, ValueError):
            if attempt == 2:
                raise
            sleep(2 ** (attempt + 1))


def public_commits(first, last):
    """Count abotang-authored commits by UTC commit date on owned public non-fork default branches."""
    from collections import Counter
    import json
    from os import getenv
    from time import monotonic
    from urllib.error import HTTPError
    from urllib.parse import urlencode

    if first > last:
        raise ValueError('Invalid date range')
    user = 'abotang'
    token = getenv('GITHUB_TOKEN')
    budget, deadline = 40, monotonic() + 120

    def pages(path, **params):
        nonlocal budget
        page = 1
        while True:
            if not budget or monotonic() >= deadline:
                raise RuntimeError('Commit request budget exhausted')
            budget -= 1
            query = urlencode(dict(params, per_page=100, page=page))
            request = Request(f'https://api.github.com/{path}?{query}', headers={
                'User-Agent': 'abotang-contribution-orbit', 'Accept': 'application/vnd.github+json'})
            if token:
                request.add_unredirected_header('Authorization', f'Bearer {token}')
            try:
                with urlopen(request, timeout=10) as response:
                    items = json.load(response)
                    more = 'rel="next"' in response.headers.get('Link', '')
                    if response.status != 200 or not isinstance(items, list) or (more and not items):
                        raise ValueError('Incomplete GitHub response')
            except HTTPError as error:
                if error.code == 409 and path.endswith('/commits'):
                    if json.load(error).get('message') == 'Git Repository is empty.':
                        return
                print(f'::warning::GitHub {path} returned HTTP {error.code}, remaining API quota: {error.headers.get("X-RateLimit-Remaining", "unknown")}')
                raise
            yield from items
            if not more:
                return
            page += 1

    counts, seen = Counter(), set()
    for repo in pages(f'users/{user}/repos', type='owner', sort='full_name'):
        if repo['private'] or repo['fork'] or repo['owner']['login'].lower() != user:
            continue
        for entry in pages(f'repos/{user}/{repo["name"]}/commits', author=user,
                           sha=repo['default_branch'], since=f'{first}T00:00:00Z',
                           until=f'{last}T23:59:59Z'):
            if entry['author'] is None or entry['author']['login'].lower() != user:
                continue
            stamp = datetime.fromisoformat(entry['commit']['committer']['date'].replace('Z', '+00:00'))
            day = stamp.astimezone(timezone.utc).date()
            if first <= day <= last and entry['sha'] not in seen:
                seen.add(entry['sha'])
                counts[day] += 1
    return counts


def route(active, weeks):
    """Cross each week once. Reverse vertical direction when it shortens the trip."""
    from collections import defaultdict
    cols = defaultdict(list)
    for x, y in sorted(active):
        cols[x].append(y)
    points = [(-2, 3)]
    def go(x, y):
        a, b = points[-1]
        while a != x:
            a += 1
            points.append((a, b))
        while b != y:
            b += 1 if y > b else -1
            points.append((a, b))
    # Use unoccupied weeks for the bends, never backtrack over the snake.
    for x in range(weeks + 1):
        y = points[-1][1]
        if cols[x]:
            lo, hi = cols[x][0], cols[x][-1]
            if lo < y < hi:
                # Avoid retracing a column on dense calendars.
                return sweep(weeks)
            go(x, hi if y <= lo else lo)
        elif cols[x+1]:
            lo, hi = cols[x+1][0], cols[x+1][-1]
            go(x, lo if abs(y-lo) < abs(y-hi) else hi)
        else:
            go(x, {3:1, 9:5, 15:3, 23:1, 27:4}.get(x % 32, y))
    go(weeks + 15, points[-1][1])
    return points


def sweep(weeks):
    points = [(-2, 3), (-1, 3), (-1, 2), (-1, 1), (-1, 0)]
    for x in range(weeks + 1):
        points.extend((x, y) for y in (range(6, -1, -1) if x % 2 else range(7)))
    points.extend((x, points[-1][1]) for x in range(weeks+1, weeks+16))
    return points


def draw_snake(active, weeks, xy):
    route_cells = route(active, weeks)
    eaten = [(n, pos) for n, pos in enumerate(route_cells) if pos in active]
    assert len(eaten) == len(active)
    steps = len(route_cells) - 1
    # Begin with the snake on screen. Time is measured in grid steps.
    period = max(15, steps * .155)
    lead = min(28, max(2, eaten[0][0]-5)) if eaten else 14
    seconds = period / steps
    path = 'M' + ' '.join(f'{a:.2f},{b:.2f}' for a,b in map(xy, route_cells))
    def moving(i, sprite, rotate='0'):
        return (f'<g>{sprite}<animateMotion begin="{(i-lead)*seconds:.4f}s" '
                f'dur="{period:.4f}s" rotate="{rotate}" repeatCount="indefinite">'
                '<mpath xlink:href="#track"/></animateMotion></g>')
    def interval(start, end, inside='1', outside='0'):
        marks = [(0, inside if start==0 else outside)]
        if start: marks.append((start, inside))
        if end < steps: marks.append((end, outside))
        marks.append((steps, outside))
        times = ';'.join(f'{n/steps:.6f}' for n,v in marks)
        values = ';'.join(v for n,v in marks)
        return (f'<animate attributeName="opacity" calcMode="discrete" begin="{-lead*seconds:.4f}s" '
                f'dur="{period:.4f}s" repeatCount="indefinite" keyTimes="{times}" values="{values}"/>')
    head = ('<rect x="-9" y="-9" width="19" height="18" rx="5" fill="#8bffdb"/>'
            '<path fill="#0a1a32" d="M2 -7h4v5H2zM2 2h4v5H2z"/>'
            '<path fill="#ff796f" d="M10 -1h5v-2h2v2h-2v2h2v2h-2V1h-5z"/>')
    bits = [f'<defs><path id="track" d="{path}"/></defs>']
    score, sparkles, targets = [], [], []
    colors = ['#4a80bf','#469ed1','#20b7c4','#23d6c4','#56ebbd']
    for i in reversed(range(1, min(12, 6+len(active)))):
        size = 17 - min(5,i//2)
        c = colors[max(0,5-i)]
        body = moving(i, f'<rect x="{-size/2}" y="{-size/2}" width="{size}" height="{size}" rx="4" fill="{c}"/>')
        if i>5:
            body = f'<g opacity="0">{interval(eaten[i-6][0],steps)}{body}</g>'
        bits.append(body)
    bits.append(moving(0, head, 'auto'))
    for n, pos in eaten:
        x, y = xy(pos)
        color = COLORS[active[pos]]
        targets.append(f'<g class="fruit" transform="translate({x:.2f} {y:.2f})" fill="{color}"><use xlink:href="#fruit"/>{interval(n,steps,".26","1")}</g>')
        sparkles.append(f'<g transform="translate({x:.2f} {y:.2f})" opacity="0" fill="{color}"><use xlink:href="#pop"/>{interval(n, n+1.65)}</g>')
    starts = [0] + [n for n,pos in eaten] + [steps]
    for i, (a,b) in enumerate(zip(starts, starts[1:])):
        value = 'CLEAR!' if i == len(active) and i else f'{i:02} / {len(active):02}'
        score.append(f'<text x="985" y="269" text-anchor="end" opacity="0">{value}{interval(a,b)}</text>')
    return (f'<g>{"".join(targets)}</g><g class="motion"><g clip-path="url(#board)">'
            + ''.join(bits) + '</g>' + ''.join(sparkles)
            + '<g class="score" font-family="Consolas,monospace" font-weight="bold" font-size="18" fill="#78f9da">'
            + '<text x="798" y="269" fill="#91a9cf">SCORE</text>' + ''.join(score) + '</g></g>')


def render(days, commits=None, asof=None):
    first, last = min(days), max(days)
    sunday = first - timedelta(days=(first.weekday() + 1) % 7)
    weeks = (last - sunday).days // 7
    def xy(pos):
        week,row = pos
        return (53 + 934 * week / weeks, 105 + 18 * row)
    grid, labels, active = [], [], {}
    previous_label = -100
    for day, level in days.items():
        pos = divmod((day - sunday).days, 7)
        x, y = xy(pos)
        grid.append(f'M{x-7:.2f} {y-7}h14v14h-14z')
        if (day == first or day.day == 1) and x - previous_label > 32 and x < 990:
            labels.append(f'<text x="{x:.2f}" y="85">{day.month}月</text>')
            previous_label = x
        if level:
            active[pos] = level
    # Commit counts and calendar levels measure different things.
    stats = ''
    detail = ''
    if commits is not None:
        label = '次提交' if asof == last else f'次提交（截至 {asof:%m/%d}）'
        stats = f'<text x="786" y="48" text-anchor="end"><tspan class="num">{commits}</tspan> {label}</text>'
        detail = f'截至 {asof}，自有公开非派生仓库的默认分支中有 {commits} 次署名为 abotang 的提交。'
    stamp = f'data-commits="{commits}" data-asof="{asof}"' if commits is not None else ''
    legend = ''.join(f'<rect x="{435 + i*19}" y="256" width="14" height="14" rx="3" fill="{color}"/>' for i,color in enumerate(COLORS))
    return f'''<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1040" height="292" viewBox="0 0 1040 292" role="img" aria-labelledby="title desc" {stamp}>
<title id="title">贡献贪吃蛇 · abotang</title>
<desc id="desc">{first} 至 {last}，GitHub 贡献日历中有 {len(active)} 个活跃日。{detail}小蛇每吃掉一天的果实，得分加一。</desc>
<style>
text {{font-family:"Segoe UI","Microsoft YaHei","PingFang SC",sans-serif}}
.num {{font:bold 29px Consolas,monospace;fill:#83f5d6}}
@media (max-width:560px) {{
  .caption {{font-size:33px}} .num {{font-size:38px}}
  .stats {{font-size:25px}} .months {{font-size:19px}}
  .legend {{font-size:21px}} .score {{font-size:24px}}
}}
@media (prefers-reduced-motion:reduce) {{.motion {{display:none}} .fruit {{opacity:1!important}}}}
</style>
<defs>
  <linearGradient id="bg" x2="1" y2="1"><stop stop-color="#0b1b33"/><stop offset="1" stop-color="#0d152c"/></linearGradient>
  <pattern id="lines" width="5" height="5" patternUnits="userSpaceOnUse"><path stroke="#4a7c9e" stroke-opacity=".05" d="M0 0H5"/></pattern>
  <clipPath id="board"><rect x="38" y="90" width="966" height="142"/></clipPath>
  <g id="fruit"><circle r="12" opacity=".17"/><path d="M-7-4h14v9H4v2H-4V5H-7Z"/><path fill="#97f7af" d="M-1-4v-4h3v2h3v2Z"/><path d="M-5-2h3v3h-3z" fill="#fff4d8"/></g>
  <path id="pop" d="M-13-13h4v4h-4ZM9 9h4v4H9ZM9-13h4v4H9ZM-13 9h4v4h-4ZM-2-17h4v4h-4ZM-2 13h4v4h-4Z"/>
</defs>
<rect x="1" y="1" width="1038" height="290" rx="18" stroke="#243652" stroke-width="2" fill="url(#bg)"/>
<rect x="2" y="2" width="1036" height="288" rx="17" fill="url(#lines)"/>
<g transform="translate(40 24)" shape-rendering="crispEdges">
  <path fill="#76f4d8" d="M4 4h4V0h22v4h5v5h3v16h-9v-4h-5v-4H14v4H9v4H0V9h4Z"/>
  <path fill="#142641" d="M8 6h4v4h4v4h-4v4H8v-4H4v-4h4zM24 11h4v4h-4zM29 6h4v4h-4z"/>
</g>
<text class="caption" x="94" y="48" font-size="25" font-weight="700" fill="#fff5dd">贡献贪吃蛇</text>
<g class="stats" fill="#c6d7ef" font-size="17">{stats}<text x="992" y="48" text-anchor="end"><tspan class="num">{len(active)}</tspan> 个活跃日</text></g>
<g class="months" text-anchor="middle" fill="#99b2d2" font-size="14">{''.join(labels)}</g>
<path d="{' '.join(grid)}" fill="{COLORS[0]}"/>
<path d="M42 237H997" stroke="#273651"/>
<g class="legend" font-size="15" fill="#a9bbd9"><text x="44" y="268">{first}  —  {last}</text>
<text x="356" y="268">贡献少</text>{legend}<text x="541" y="268">多</text></g>
{draw_snake(active, weeks, xy)}
</svg>
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, help='Read a saved GitHub contributions HTML file')
    parser.add_argument('--commits', type=int, help='Replay a known public commit count offline')
    args = parser.parse_args()
    days = read_calendar(args.source.read_text(encoding='utf-8')) if args.source else fetch_calendar()
    last = max(days)
    count, asof = args.commits, last
    if args.source is None and count is None:
        try:
            count = sum(public_commits(min(days), last).values())
        except (URLError, TimeoutError, ValueError, RuntimeError, KeyError, OSError) as error:
            print(f'::warning::Commit count unavailable ({type(error).__name__}). Showing the last verified count if recent.')
            if OUTPUT.exists():
                old = ET.parse(OUTPUT).getroot()
                if old.get('data-asof'):
                    asof = date.fromisoformat(old.get('data-asof'))
                    if last - timedelta(days=7) <= asof <= last:
                        count = int(old.get('data-commits'))
    svg = render(days,count,asof).encode('utf-8')
    ET.fromstring(svg)
    if not OUTPUT.exists() or OUTPUT.read_bytes() != svg:
        temporary = OUTPUT.with_suffix('.svg.tmp')
        temporary.write_bytes(svg)
        temporary.replace(OUTPUT)
    print(f'Public calendar: {min(days)} through {last}, {sum(level > 0 for level in days.values())} active days, commits: {count}')


if __name__ == '__main__':
    main()


