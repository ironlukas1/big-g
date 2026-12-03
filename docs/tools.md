# Big G tools

Every tool the agent can call, with the description the model sees. Generated from the live agent.

**69 tools + 2 MCP servers**

| tool | what it does |
|---|---|
| `homelab_status` | Current state of the homelab: disks, memory, load, firing alerts, broken or stopped containers, last backup result. |
| `container_logs` | Last log lines of one Docker container on the server. |
| `restart_container` | Restart one Docker container on the server and return its new state. Refuses n8n itself, and Home Assistant during the day. |
| `free_disk_space` | Remove unused Docker images older than 7 days (keeps space:v* rollback images) and old build cache on the server. Returns what was freed. |
| `list_task_cards` | Names of the user's project cards in the Obsidian Brain (where tasks go). |
| `add_task` | Add an open task to one of the user's Brain project cards, optionally with a due date. |
| `due_tasks` | Open tasks from the user's Brain that are overdue or due within the next N days. |
| `media_search` | Search movies and TV shows (TMDB via Seerr) and see whether they are already on Jellyfin or requested. |
| `media_request` | Request a movie or a whole TV show in Seerr so Radarr/Sonarr download it to Jellyfin. Use the mediaType and tmdbId from media_search. |
| `ask_claude` | Hand a task to Claude Code running on the server (full shell, sudo, files, code, homelab configs, the Brain vault). Use for anything your own tools can't do: fixing or changing configs, writing code or scripts,… |
| `claude_tasks` | Newest tasks handed to Claude Code (AI Inbox): status (queued, running, needs-you, done, failed) and the result text. |
| `list_watches` | the user's open watchlist: things to keep an eye on (prices, releases, news, events) and message about when they happen. |
| `add_watch` | Add something to the user's watchlist. Write it as a checkable condition, e.g. 'RTX 5090 below 1800 EUR at a Slovak shop (alza.sk, datart.sk, nay.sk)' or 'GTA VI PC release date officially announced'. |
| `close_watch` | Close a watch once it has triggered or the user no longer wants it. Pass the exact text from list_watches and a short note of what happened. |
| `jellyfin_search` | Search what is actually in the user's Jellyfin library (movies, shows, episodes). |
| `jellyfin_recent` | The newest movies and episodes added to Jellyfin, newest first. |
| `homelab_read` | Read-only look into homelab services (keys are added and secrets hidden for you). service + API path + optional query params. Useful paths: jellyfin: /Items/Counts, /Sessions (who is watching now), /Items… |
| `list_containers` | Every Docker container on the server with image, state, uptime and compose project. |
| `promql` | Run a Prometheus (PromQL) instant query on the server's monitoring: node_exporter (CPU, RAM, disks, network, temps), cAdvisor (per-container CPU/RAM: container_memory_usage_bytes{name=...}), exportarr… |
| `homelab_docs` | The full map of the homelab (AGENTS.md): machines, every service and its URL, schedules, backups, firewall, change log. Read it when asked how something is set up. |
| `news` | Fresh headlines from curated feeds in the user's interests (Hacker News, The Verge AI, Hugging Face, Ollama, Simon Willison, GTA VI news, PC Gamer, Ars gaming, GamingOnLinux, Phoronix, selfh.st, CachyOS, OMG Ubuntu,… |
| `claude_usage` | the user's Claude plan usage right now: % of the 5-hour limit and the weekly limit used and left, when each resets, and the model of the latest Claude session. Per-task usage (model, % of each limit that task used)… |
| `brain_budget` | Your own running cost: OpenRouter spending on the user's key (usage today/this week/this month in USD, the key's limit and what is left). Use when the user asks what you cost, and in check-ins. |
| `school_day` | the user's school day from EduPage: timetable (subject, time, teacher, room, cancelled lessons) and substitutions/changes for one date. |
| `school_updates` | Recent EduPage items: homework, tests and exams (with due dates), teacher messages, school events. Grades are deliberately not included. |
| `gmail_inbox` | the user's Gmail inbox: recent mails with uid, from, subject, date, unread flag, labels and a text snippet. |
| `gmail_archive` | Archive mails (remove them from the Inbox; they stay in All Mail, nothing is deleted). Use the uids from gmail_inbox. |
| `gmail_label` | Add a Gmail label to mails (creates the label if needed). Use the uids from gmail_inbox. |
| `calendar_events` | Events in the user's Google Calendar between two times (the phone calendar too, if it syncs with Google). |
| `calendar_add_event` | Add an event to the user's own Google Calendar. Never invites anyone. |
| `google_tasks_list` | Open tasks/reminders in the user's Google Tasks (default list), with due dates and ids. |
| `google_tasks_add` | Add a reminder/to-do to the user's Google Tasks (shows on the phone), optionally with a due date. |
| `google_tasks_done` | Mark a Google Tasks item as completed. Use the id from google_tasks_list. |
| `slack_channels` | Channels in the student company's Slack (id, name, topic, purpose). |
| `slack_history` | Recent messages in one student-company Slack channel (use the channel id from slack_channels). |
| `slack_search` | Search the student company's Slack (the student company; all channels the user is in). Slack search syntax works: keywords, from:@name, in:#channel, after:YYYY-MM-DD, to:me, has:link. |
| `drive_search` | Search the user's Google Drive. Pass a Drive query, e.g. name contains 'biznis plan' and trashed = false, or fullText contains 'faktura' and trashed = false, or mimeType = 'application/vnd.google-apps.spreadsheet'.… |
| `drive_read` | Read the text of one Drive file by id (from drive_search): Google Docs and Slides as text, Sheets as CSV, plain text files as-is. PDFs and images only return their details. |
| `drive_save_note` | Save text as a new file in the root of the user's Google Drive (e.g. notes, a research summary, a draft). Never overwrites anything. |
| `contacts_search` | Look up people in the user's Google Contacts by name, email or phone: names, emails, phone numbers, birthdays, organization. Read-only. |
| `menufy_activity` | menufy (restaurant app, team project on GitHub ironlukas1/menufy): commits by teammates in the last N days, open pull requests, and whether menufy.misaligned.dev is up. |
| `online_firma_status` | online-firma (the user's receipts/invoices to POHODA app at online-firma.sk) over the last N hours: new users (emails masked) and companies, document reading jobs and failures, open POHODA sync errors, when the… |
| `week_review` | What happened in the user's projects over the last N days according to the Brain: tasks ticked off per project card, open task counts, and titles of Claude work sessions. |
| `phone_push` | Urgent push notification to the user's phone (through Home Assistant). Only for server problems you could not fix, or that are critical and still broken after your fix. One line: what is broken and that the user… |
| `journal_add` | Save an entry to the user's journal in the Brain (today's note). |
| `journal_read` | Read the user's journal for one day. |
| `state_note_read` | Read your living 'state of the user' note (goals, deadlines, projects, people, what the user is waiting on). Read it before deciding what is worth a ping. |
| `state_note_write` | Replace the 'state of the user' note with an updated version (full markdown, the server ~150 lines). |
| `ping_budget` | Ask before any proactive message (not for replies to the user). priority=high only for urgent things (deadline today, something broken you can't fix, something the user asked to be told about); otherwise normal.… |
| `research_queue` | Topics waiting to be researched overnight. |
| `research_add` | Queue a topic for overnight research (the report is saved to Drive by morning). |
| `research_done` | Mark a queued research topic as done, with the Drive file name. |
| `price_track` | Start tracking the price of a product page (Slovak shops etc.), optionally with a target price in EUR. |
| `price_untrack` | Stop tracking a product. |
| `price_record` | Record today's price for a tracked product; returns whether it is a new 30-day low or below target. |
| `price_list` | Tracked products with last price, lowest price and target. |
| `my_week` | Your own last N days: runs per source, errors, cost, most used tools, and what the user asked you. For the weekly self-review. |
| `ha_context` | Home Assistant at home: current weather + next 12 hours, and whether the gaming PCs, P620, dell and the TV are on. |
| `ha_action` | Turn on/off one of five Wake-on-LAN switches (two PCs, the AI box, the old server, the TV). The user approves each action. |
| `security_digest` | Security summary for the last N days: failed SSH attempts by IP, successful SSH logins, TLS certificates expiring within 21 days, monitoring targets down, container updates. |
| `gmail_search` | Search all of the user's Gmail (archived too) with Gmail search syntax, read-only: label:sorted-receipts newer_than:30d, label:sorted-jobs newer_than:7d, from:x, subject:x. Returns from, subject, date, labels,… |
| `deal_searches` | the user's saved Bazos/Vinted deal searches (site, query, the server price). |
| `deal_watch_add` | Save a Bazos or Vinted deal search. Bazos is checked automatically every few minutes; Vinted in the daily price check. |
| `deal_watch_remove` | Stop a saved deal search. |
| `deal_seen` | Report the listing URLs you saw for a saved Vinted search; returns only the ones not seen before (the first report of a search only records them). |
| `opportunities` | Open opportunities already suggested to the user (jobs, competitions, events, courses). Check before suggesting anything. |
| `opportunity_add` | Save a job, competition, event or course you are suggesting to the user. |
| `opportunity_done` | Tick off an opportunity when the user applied, signed up or said no. |
| `told_recently` | What you (Big G, in any run: briefings, events, alerts, check-ins) already told the user today and the two days before. Read it before any message you send on your own. |

## MCP servers

| server | what it does |
|---|---|
| `browser` | Big G's own headless Chromium on the server (no saved logins): open pages, read them, click, type, fill forms, screenshots. |
| `scrapling` | Stealth page fetcher for single pages that block normal bots (Cloudflare checks). |
