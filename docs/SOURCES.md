# Where InternSearch finds companies and openings

Research done on 9 Dec 2026. Each item was checked live that day.

## The careers-page crawler

Code: `hunter/sources/careers_crawl.py`, `discover_companies.py`, `ats.py` and `polite.py`.

**Each hourly run**
1. Now and then (weekly), the company list is refreshed from the sources below and saved in the `companies` table of `data/hunter.db`.
2. For a company known only by its website, its careers page is looked for in this order:
   - a job-board link on the home page;
   - a careers or jobs link;
   - the paths `/careers`, `/jobs`, `/join-us`;
   - `sitemap.xml`.
3. Up to 1,500 due companies are checked within 10 minutes, most promising first.
4. Board jobs listed without a description (Zoho Recruit, Freshteam, Workable, Breezy) and new openings on a company's own
   page are opened one by one (up to 10 per company per check), so "2+ years required" or "course fee" can be seen.
   Small Indian companies are checked before foreign boards.
5. Only openings you can take are kept: located in India, or remote at a company that hires in India.
   A "Remote" role at a US company with no Indian openings, or a title naming another region ("Latin America", "EMEA"), is dropped.
6. Openings in your roles go through the normal filter and AI check. Every new match is posted to the Telegram group once.
   The website has a **Careers pages** tab in the same style as Browse all: filters for where (South India, rest of
   India, remote), state, city, job type, work style, match score, the board it was found on and company type, plus a
   **Companies hiring** view with a link to each company's careers page.
   South Indian companies (Tamil Nadu, Karnataka, Kerala, Telangana, Andhra Pradesh, Puducherry) are checked first.
   Hiring agencies and HR outsourcing firms (e.g. "talentxplore", "… HR Solutions") are filtered out like course sellers.

   **Company check (`hunter/company_check.py`).** Every company with an opening on the website is checked before
   it is shown or sent to Telegram: its home page is scanned for course-selling signs ("enroll now", "course fee",
   "internship certificate", "100% placement"…; two different signs block it), then the AI judges it employer,
   course seller, certificate-internship provider, staffing agency or unclear. Only "employer" is shown; a company
   not yet checked waits for the next hourly run. A blocked company's every posting is blocked, now and later.
   Checks are redone after 30 days.

   The goal is zero paid-course or certificate companies. These layers make one getting through very unlikely, but
   no automatic check can promise 100%: if you see one, press "Not interested" and add its name to
   `paid_course_filter.companies` in `config.yaml`.

**How often a company is re-checked**

| What the last check found | Next check |
|---|---|
| Openings in your roles | about 8 h |
| Openings in India | about 1 day |
| Only foreign openings | about 6 days |
| No openings | about 3 days |
| Error | backs off up to 30 days; stops after 6 errors in a row |

Thousands of companies are covered over a few days.

**Politeness rules**
- robots.txt is checked before every page or API request.
- No login, no cookies kept.
- One request at a time per site, 2 s apart. Shared job-board APIs get 0.5 s.
- Timeouts of 6 s to connect and 15 s to read. Responses are capped at 4 MB.
- Careers pages are fetched conditionally (ETag / Last-Modified, plus a content hash), so an unchanged page costs one small request.
- User-Agent: `InternSearchBot/1.0; personal job search; respects robots.txt`.
- One broken site never stops a run.

## Deeper company search (17 Dec 2026)

- **Hiring right now** (`hunter/sources/hiring_now.py`, every run): every company that LinkedIn, Internshala, Naukri,
  Indeed, Unstop, Telegram or Google Jobs showed with a genuine opening in the last 30 days (only postings that passed
  every filter: no course sellers, no pay-to-intern, fresher level, South India or remote) is checked first: its own
  careers page often has more roles than the one posting. A known company is matched by website or name; a new one
  is added from the posting's website or HR email domain, else its site is looked up (`<name>.com / .in / .co.in /
  .ai / .io / .tech`, kept only when the site's own title names the company; 40 lookups per run, each name tried once
  a month).
- **Every Indian (.in) careers page in Common Crawl** (`hunter/sources/cc_table.py`): Common Crawl's parquet URL
  index on data.commoncrawl.org (sturdier than the often-overloaded index API). Only the 2-3 files holding India's
  addresses are opened, and only the needed columns. One snapshot gave ~6,900 .in / .co.in sites with a /careers,
  /jobs, /join-us, /internships ... page, also under /en/, /about-us/, /company/ (5,300 new); 20 snapshots are
  read, two per run. The file server throttles bursts: files are asked for four at a time, retried after a pause,
  and a half-read snapshot carries on next run. Colleges, schools, government,
  hospitals, coaching, training, placement and job-portal sites are left out; the company check blocks any course
  seller before an opening is shown. The same files give Keka, Zoho Recruit, Freshteam and Kula boards.
- **City-by-city web searches** on the job-board hosts and on startup careers pages (Chennai, Coimbatore, Madurai,
  Trichy, Salem, Erode, Kochi, Trivandrum, Kozhikode, Thrissur, Bengaluru, Mysuru, Mangaluru, Hyderabad, Vizag,
  Vijayawada); a result that is a company's own careers page is watched directly.
- **Incubators and funds**: IIT Madras Incubation Cell (its portfolio JSON, ~425 startups), VIT TBI, CIE IIIT
  Hyderabad, Villgro, Nativelead, India Quotient, Elevation Capital, and the per-company pages of Kalaari, Stellaris,
  3one4, Inflexor and Blume (read a few at a time, resumable).
  Checked and not usable: StartupTN (signed, obfuscated requests), T-Hub and Startup India (lists drawn by
  JavaScript), Getro / Consider VC job boards (robots.txt / session only), data.gov.in (robots.txt), WE Hub (site
  looks compromised).
- **Budget**: "in your roles" now counts only roles you can take (India, or remote at a company hiring in India); a
  company with roles only abroad is checked once a month instead of every 8 hours. Each run checks up to 6,000
  companies in 12 minutes (2,600 took ~6; 5,800 took ~14), a third of them websites whose careers page isn't known yet, companies hiring now first.
- **Dropped**: the old Common Crawl search-API reader (`skip_company_sources: [commoncrawl]`): 7 minutes a run
  for no new boards, and its boards were mostly foreign; that time goes to checking companies.
- **New companies first**: Find jobs, Careers pages, Companies and Startups show a **New** badge and list companies
  whose first role for you appeared in the last 3 days first.

## Job boards (ATS) read

| Board | Link on company sites | Endpoint used | robots.txt |
|---|---|---|---|
| Keka Hire | `{slug}.keka.com/careers` | `/careers/api/jobs/default/active`, or `/careers/api/embedjobs/default/active/{id}` for custom-themed portals | allows `/careers` only |
| Zoho Recruit | `{slug}.zohorecruit.in` / `.com` | `/jobs/Careers` page: job list in the hidden `#jobs` input | allows `/jobs/*` |
| Freshteam | `{slug}.freshteam.com/jobs` | `/jobs` HTML. The JSON widget is disallowed, so it is not used | allows `/jobs` |
| Lever | `jobs.lever.co/{slug}` | `api.lever.co/v0/postings/{slug}` | allowed |
| Greenhouse | `boards.greenhouse.io/{slug}` | `boards-api.greenhouse.io/v1/boards/{slug}/jobs` | allowed |
| Ashby | `jobs.ashbyhq.com/{slug}` | `api.ashbyhq.com/posting-api/job-board/{slug}` | allowed |
| Workable | `apply.workable.com/{slug}` | `/api/v3/accounts/{slug}/jobs` | allowed |
| Recruitee | `{slug}.recruitee.com` | `/api/offers/` | allowed |
| Breezy | `{slug}.breezy.hr` | `/json` | allowed |
| Teamtailor | `{slug}.teamtailor.com` | `/jobs.rss` | allowed |
| Personio | `{slug}.jobs.personio.de` | `/xml` | allowed |
| BambooHR | `{slug}.bamboohr.com/careers` | `/careers/list` | allowed |
| Rippling | `ats.rippling.com/{slug}` | `api.rippling.com/platform/api/ats/v1/board/{slug}/jobs` | allowed |
| Workday | `{tenant}.wdN.myworkdayjobs.com/{site}` | `/wday/cxs/{tenant}/{site}/jobs` with the board's own India location filter, then `/wday/cxs/.../job/...` for roles in your field (15 per board) | allows the jobs API |
| Eightfold | `{tenant}.eightfold.ai/careers` | `/api/apply/v2/jobs?domain=...&location=India`, or `/api/pcsx/search` on migrated tenants | allows `/api/apply`, `/api/pcsx` |
| Kula and other careers pages | `careers.kula.ai/{slug}`, any `/careers` page | schema.org JobPosting markup, else links that look like single openings. A few new ones are opened for location and details | checked per site |

**Not read, on purpose**

| Platform | Why |
|---|---|
| SmartRecruiters API | robots.txt allows only LinkedIn's crawler. It also gave 0 good matches. |
| Darwinbox (recognised, not read) | Its firewall turns away every non-browser client (HTTP 403 whatever the headers); faking a browser would be dodging bot detection. |
| Turbohire | robots.txt `Disallow: /` (Googlebot only). |
| Superset | Campus platform; jobs are behind a student login. |
| HireQuotient, SpringRecruit | No public job boards. |

Workday and Eightfold were added in Dec 2026 following career-ops (github.com/career-ops-hq/career-ops, MIT). Workday
used to answer HTTP 429 to automated clients; in Dec 2026 it answered the honest InternSearch User-Agent normally. If a
tenant answers 429 again, that board is skipped for the run: never retried around, never disguised.

**Possible later:** JazzHR (its sitemaps list about 4,400 boards), Oracle Recruiting Cloud (JPMorgan, Oracle, Amex,
Dell: the API works but needs per-company location ids).

## Where companies come from

| Source | Size (Dec 2026) | Notes |
|---|---|---|
| `companies.yaml`, `config.yaml` `career_pages` / `careers_crawl.extra_sites` | ~45 | your own lists |
| YC open data `yc-oss.github.io/api/companies/all.json` | 165 active Indian companies | of 6,414 YC companies |
| Wikidata query service | ~390 Indian software / IT companies with a website | thin on small firms |
| Wikidata, South India | ~1,300 organisations headquartered in 27 South Indian cities, minus universities, hospitals, newspapers, TV and government bodies | big and mid-size firms mostly |
| Infopark Kochi `infopark.in/companies` | companies in the park, with their websites | robots.txt allows; ~8 pages |
| UL Cyberpark Kozhikode `ulcyberpark.com/companies` | ~47 companies in the park with their websites | no robots.txt restrictions |
| Hyderabad startup maps on GitHub (`shivtchandra/hydstartuplist`, `Amarendar112/hyderabad-startups-map`) | ~1,800 Hyderabad startups with websites and careers links, plus ~350 job boards | names, websites and links only |
| `hemant2ai/India-Startups-Hiring` (MIT) | YC India, Rainmatter, Peak XV Surge and Shark Tank startups with careers links | |
| Technopark Thiruvananthapuram | ~500 companies via the directory the site itself loads (`/api/paginated-companies`) and each company's page for its website | robots.txt allows; resumes across runs |
| GitHub `hemanth/bangalore-startups` `startups.json` | 1,788 Bangalore startups | old list; dead sites are dropped after a check |
| GitHub `amit0rana/Indian-Startups`, `rideIT/IndianStartUpsHiring` | ~250 links | small, older lists |
| GitHub `harshamv/Bangalore-startups-companies-list` | ~600 Bangalore startups | HTML links in the README |
| GitHub `AshutoshMore142k4/pune_hiring_startups` `seed/companies.csv` | ~45 Pune startups | has careers URLs and job-board slugs |
| Fliar BI `Busineessfree/india-startup-funding` sample CSV | ~2,160 funded Indian startups (2015-2026), with city | CC BY-NC 4.0, attribution "Fliar BI"; personal, non-commercial use |
| GitHub `chennai-startups/chennai-startups.github.io`, `ragupathis/chennai-startups` | ~50 Chennai product startups | small, older lists |
| VC / incubator portfolio pages (`config.yaml` `startup_portfolio_pages`): Better Capital, Prime Venture Partners, NSRCEL (IIM Bangalore) | ~260 funded startups | daily; only pages whose HTML holds the company links (most fund sites draw theirs with JavaScript and give nothing) |
| Common Crawl `careers.kula.ai/*` | Kula (Indian ATS) hosted careers pages | read as careers pages |
| GitHub `pHequals7/isjb` `data/*.json` | ~490 VC-backed Indian startups (Accel, Peak XV, Lightspeed, Nexus, Bessemer, GC, Blume) | has domains |
| Common Crawl URL index (`index.commoncrawl.org`) | Nov 2026 snapshot: ~220 Keka, ~100 Freshteam, ~16 + 57 Zoho Recruit boards; plus Lever, Greenhouse, Ashby... | reads the 12 newest snapshots, newest first (each one caught different companies); often overloaded (502/504), so it retries and every finished board/snapshot pair is remembered, so later runs carry on |
| Web search on the board hosts (`careers_crawl.board_search_queries`, e.g. `site:jobs.lever.co intern India`) | new each week | Tavily / Serper, one search per query, weekly; every Lever, Greenhouse, Ashby, Workable, Keka, Zoho, Workday or Eightfold board in the results is added. Idea from career-ops |

The discovery sources are machine-readable datasets with documented APIs. They are used as documented: a descriptive User-Agent, one request at a time, and at most weekly. Company websites and job boards are only read where their robots.txt allows.

**Not usable:** Startup India / DPIIT (its data API's robots.txt disallows all bots; the public DPIIT datasets on GitHub hold counts per state, not companies), NASSCOM and the MCA company master data (no machine-readable list with websites), StartupTN and T-Hub (no public directory pages).

## Indian job sites not read

| Site | Why |
|---|---|
| Cutshort, Instahyre, Hirist, Wellfound | robots.txt mostly allows job pages, but their terms forbid scraping or automated access. |
| Naukri | Its terms page could not be opened (403); Hirist's owner, Info Edge, forbids crawling in its terms. |

Jobs from these sites still arrive through Google Jobs (JSearch) and through job-alert emails. For the alert emails, `GMAIL_APP_PASSWORD` must be set in `.env`.
