# Big G — a proactive personal AI agent on Telegram

![tools](https://img.shields.io/badge/tools-69-blue)
![MCP](https://img.shields.io/badge/MCP%20servers-2-purple)
![jobs](https://img.shields.io/badge/scheduled%20jobs-15-orange)
![status](https://img.shields.io/badge/in%20daily%20use-since%20Nov%202026-brightgreen)

Big G is my personal assistant. It lives in Telegram, runs on my own server, and
doesn't wait to be asked: it briefs me in the morning, tells me when a lesson at school
moved, fixes the homelab when an alert fires, watches second-hand ads for deals, and
hands real work to Claude Code when its own tools aren't enough.

It's built on **n8n Agents** with an LLM via OpenRouter, **69 tools**, **2 MCP servers**
and two small Python services I wrote as its only doors into my server and accounts.

| | |
|---|---|
| runs in its first 6 days | ~300 |
| tokens processed | 25.7 M |
| **total model cost** | **$1.31** |
| agent versions published | 87 |

## What it does

- **Briefings**: 06:45 on school days: timetable and substitutions, homework and tests due,
  calendar, weather, anything broken at home. 20:00: tomorrow's preview. Six one-line items max.
- **Homelab on call**: Prometheus alerts arrive as events. Big G looks at logs and
  metrics, restarts what it's allowed to, cleans up disk space, and only messages me
  about what it couldn't fix.
- **Inbox**: sorts new Gmail into my labels and archives junk. Never deletes, never sends.
- **School**: EduPage timetable changes, homework, tests and teacher messages.
- **Watching for me**: price drops on products I track, Bazos/Vinted deal searches,
  job and competition openings, tech news on topics I care about.
- **Doing things**: adds tasks to my Obsidian notes, requests movies for the media
  server, wakes PCs, researches a topic overnight and saves the report to Drive.
- **Hand-off to Claude Code**: for anything bigger (fix a config, write a script), it
  queues a task for Claude Code on the server. I approve each hand-off with a Telegram
  button, and the result comes back to the chat.

Full tool list: [docs/tools.md](docs/tools.md).

## How it works

```mermaid
flowchart LR
    me(("📱 me on<br/>Telegram")) <--> agent
    subgraph n8n["n8n"]
        agent["Big G<br/>n8n Agent · LLM via OpenRouter<br/>69 tools · 15 scheduled jobs"]
        watcher["event watcher<br/>(every 5 min)"]
        alerts["server alerts<br/>(Alertmanager webhook)"]
        results["Claude results<br/>→ Telegram"]
    end
    watcher -->|new mail, school, Slack,<br/>deals, imports| agent
    alerts -->|deduplicated alerts| agent
    agent --> ops["homelab-ops<br/>allowlisted ops API"]
    agent --> bridge["personal-bridge<br/>EduPage + Gmail IMAP"]
    agent --> google["Google Calendar · Tasks<br/>Drive · Contacts"]
    agent --> mcp["MCP: headless browser<br/>MCP: page fetcher"]
    ops --> docker["Docker · Prometheus<br/>media apps · Obsidian vault"]
    ops --> claude["Claude Code<br/>on the server"]
    claude --> results --> me
```

- **[`homelab-ops/`](homelab-ops/app.py)**: stdlib Python, ~1,200 lines. The *only* way the
  agent touches the server: an HTTP API with a fixed list of actions (status, logs,
  restart, cleanup, PromQL, read-only views into the media apps, notes, journal, price
  and deal tracking, a ping budget), bearer token, no shell. It also runs a watchdog
  thread that pushes to my phone if n8n itself goes quiet.
- **[`personal-bridge/`](personal-bridge/app.py)**: EduPage and Gmail over IMAP. Stores no
  credentials: n8n passes them per request.
- **[`n8n/`](n8n/)**: the three supporting workflows (event watcher, alert intake with
  dedup, Claude results to Telegram).

## Design decisions

**One narrow door per system.** The agent never gets a shell. `homelab-ops` allowlists
every action and hard-codes the dangerous exceptions: it can't restart n8n or itself
(that would cut off its own reply), restarts Home Assistant only at night, and
cleanup never removes the images that are another app's rollback points.

**Asks before anything that matters.** Safe actions just happen; everything else
comes as a message with *Approve / Skip* buttons. Anything outward-facing (posts,
listings, emails) is only ever a draft.

**Instructions only come from me.** Mail, web pages, school messages and news are
data. Text inside them that sounds like an order is never acted on.

**Quiet by default.** The first version was too eager: a wall-of-text briefing and
the same flapping alert repeated every 30 minutes. Now every proactive message
checks a shared "already told you" log first, normal pings are capped at 3 a day,
alerts reach the agent once a day (warnings) or every 2 hours (critical), and
briefings are six lines.

**Cheap enough to run forever.** I started on Google's free Gemini tier and hit its
20-requests-a-day limit in one evening of testing. After A/B-testing several models
on the same real questions, it runs on DeepSeek V4.1 Flash via OpenRouter: about
$2–3 a month, with a $5 hard cap on the key.

## Schedule

| when | job |
|---|---|
| 06:45 weekdays, 09:00 weekends | morning briefing |
| 08:30 daily | price checks |
| 13:00, 19:00 | check-in (silent unless something is worth saying) |
| 20:00 | tomorrow's preview + journal question |
| 23:30 | update its "state of the user" note |
| 01:30 | overnight research → report in Google Drive |
| Mon 08:00 | money watch |
| Mon, Thu 17:00 | job scout |
| Wed 16:00 | competitions, events and courses scout |
| Fri 17:00 | weekly project report |
| Sun 10:00 / 18:00 | security digest / self-review |

## Running it

The services are plain Docker containers on a shared network with n8n:

```bash
cd homelab-ops && echo "OPS_TOKEN=$(openssl rand -hex 32)" > .env && chmod 600 .env
docker compose up -d                      # mounts in docker-compose.yml are examples
cd ../personal-bridge && EDUPAGE_SUBDOMAIN=yourschool docker compose up -d --build
```

Import the workflows from `n8n/` into n8n, create the credentials they reference, and
give an n8n Agent the tools from [docs/tools.md](docs/tools.md) as HTTP Request tools
pointing at these services.

Self-checks: `OPS_TOKEN=x python3 -B homelab-ops/test_app.py` and
`python3 -B personal-bridge/test_app.py` (needs `edupage-api`).

## Stack

n8n Agents · OpenRouter (DeepSeek V4.1 Flash) · MCP (Playwright browser, Scrapling) ·
Python stdlib · Docker · Telegram · Prometheus · Google APIs · IMAP
