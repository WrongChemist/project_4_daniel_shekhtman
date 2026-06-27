"""
indeed.py
Indeed job scraper. Attempts live scrape, falls back to demo data.
Demo data emphasizes geographic variety across major job markets.
"""

import asyncio
from typing import Any, Dict, List
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from scrapers.base import BaseScraper
from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)


class IndeedScraper(BaseScraper):
    source_name = "indeed"
    _BASE = "https://www.indeed.com/jobs"

    async def search(
        self,
        keywords: List[str],
        location: str = "",
        max_results: int = 25,
    ) -> List[Dict[str, Any]]:
        # Try live scrape first
        jobs = await self._try_live_scrape(keywords, location, max_results)

        # Fall back to demo data if live scrape returned nothing
        if not jobs:
            log.info("Indeed: using demo results (live scrape unavailable)")
            jobs = self._generate_demo_results(keywords, location, max_results)

        return jobs

    async def _try_live_scrape(
        self,
        keywords: List[str],
        location: str,
        max_results: int,
    ) -> List[Dict[str, Any]]:
        """Attempt to scrape Indeed's public search page."""
        query = quote_plus(" ".join(keywords))
        loc = quote_plus(location) if location else ""
        url = f"{self._BASE}?q={query}&l={loc}&limit={max_results}"
        log.info("Indeed: attempting live scrape: %s", url)

        try:
            async with httpx.AsyncClient(
                timeout=10,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    )
                },
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "html.parser")
            cards = soup.select(
                "div.job_seen_beacon, div.jobsearch-SerpJobCard, td.resultContent"
            )

            if not cards:
                log.info("Indeed: no job cards found in HTML (likely captcha)")
                return []

            jobs = []
            for card in cards[:max_results]:
                title_el = card.select_one("h2 a, h2 span, a.jobtitle")
                company_el = card.select_one("span.companyName, span.company")
                location_el = card.select_one("div.companyLocation, span.location")
                snippet_el = card.select_one("div.job-snippet, div.summary")
                link_el = card.select_one("h2 a, a.jobtitle")

                title = title_el.get_text(strip=True) if title_el else "Unknown Title"
                company = company_el.get_text(strip=True) if company_el else "Unknown"
                loc_text = location_el.get_text(strip=True) if location_el else ""
                description = snippet_el.get_text(strip=True) if snippet_el else ""
                href = ""
                if link_el and link_el.get("href"):
                    href = "https://www.indeed.com" + link_el["href"]

                jobs.append({
                    "source": self.source_name,
                    "external_id": self.make_id(title, company, loc_text),
                    "title": title,
                    "company": company,
                    "location": loc_text,
                    "url": href,
                    "description": description,
                })

            log.info("Indeed: live scrape returned %d jobs", len(jobs))
            return jobs

        except Exception as exc:
            log.info("Indeed: live scrape failed (%s: %s)", type(exc).__name__, exc)
            return []

    @staticmethod
    def _generate_demo_results(
        keywords: List[str], location: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Generate realistic demo job listings with geographic variety."""
        kw = " ".join(keywords) if keywords else "Software"

        templates = [
            {
                "title": f"Senior {kw} Engineer",
                "company": "Manhattan Digital Labs",
                "location": "New York, NY",
                "desc": (
                    f"Join our Midtown Manhattan team building high-frequency "
                    f"trading systems using {kw}. You will work on latency-critical "
                    f"applications processing millions of events per second.\n\n"
                    f"Requirements:\n"
                    f"• 5+ years {kw} experience\n"
                    f"• Strong knowledge of data structures and algorithms\n"
                    f"• Experience with financial markets or trading systems\n"
                    f"• Familiarity with cloud platforms (AWS preferred)\n\n"
                    f"On-site 3 days/week in our Financial District office. "
                    f"Compensation: $180K-$250K + performance bonus up to 40%%."
                ),
            },
            {
                "title": f"{kw} Developer",
                "company": "Bay Area Innovations",
                "location": "San Francisco, CA",
                "desc": (
                    f"Build consumer-facing {kw} applications for our SoMa-based "
                    f"startup backed by top-tier VCs ($45M Series B). Our platform "
                    f"serves 2M+ monthly active users.\n\n"
                    f"What you'll do:\n"
                    f"• Develop new features using {kw} and React\n"
                    f"• Own services end-to-end from design to deployment\n"
                    f"• Participate in on-call rotation (light, ~1 week/quarter)\n"
                    f"• Contribute to engineering blog and internal tech talks\n\n"
                    f"Hybrid schedule: 2 days in office. "
                    f"Compensation: $165K-$220K + equity + benefits."
                ),
            },
            {
                "title": f"Lead {kw} Architect",
                "company": "Lone Star Tech Group",
                "location": "Austin, TX",
                "desc": (
                    f"Lead the architecture of our {kw} platform from our new "
                    f"Austin campus near the Domain. Texas — no state income tax!\n\n"
                    f"Responsibilities:\n"
                    f"• Design scalable {kw} microservices architecture\n"
                    f"• Mentor a team of 8 engineers across two squads\n"
                    f"• Drive migration from monolith to microservices\n"
                    f"• Establish coding standards and review processes\n\n"
                    f"Requirements: 7+ years {kw}, architecture experience, "
                    f"Kubernetes, event-driven design. Relocation package available. "
                    f"Compensation: $170K-$230K + RSUs."
                ),
            },
            {
                "title": f"{kw} Cloud Engineer",
                "company": "Pacific Northwest Systems",
                "location": "Seattle, WA",
                "desc": (
                    f"Design and operate cloud infrastructure for our {kw} "
                    f"platform from our Bellevue office overlooking Lake Washington.\n\n"
                    f"What you'll do:\n"
                    f"• Build and maintain {kw} services on AWS\n"
                    f"• Implement infrastructure as code (Terraform/CDK)\n"
                    f"• Design multi-region disaster recovery strategies\n"
                    f"• Optimize cloud spend (currently $500K/month)\n"
                    f"• Automate security compliance and auditing\n\n"
                    f"Requirements: 4+ years {kw} + cloud engineering, "
                    f"AWS certifications preferred. Hybrid 3/2 schedule. "
                    f"Compensation: $160K-$215K + annual bonus."
                ),
            },
            {
                "title": f"Junior {kw} Developer",
                "company": "Windy City Software",
                "location": "Chicago, IL",
                "desc": (
                    f"Start your career in {kw} development at our Chicago Loop "
                    f"office. Perfect for bootcamp grads or recent CS graduates.\n\n"
                    f"What we offer:\n"
                    f"• Structured 6-month mentorship programme\n"
                    f"• Pair programming with senior engineers daily\n"
                    f"• $5,000 annual learning and conference budget\n"
                    f"• Clear promotion track (Junior → Mid in 18 months)\n\n"
                    f"Requirements: Basic {kw} knowledge, eagerness to learn, "
                    f"portfolio or personal projects demonstrating initiative. "
                    f"Compensation: $75K-$95K + benefits. Visa sponsorship available."
                ),
            },
            {
                "title": f"{kw} Backend Engineer",
                "company": "Peachtree Analytics",
                "location": "Atlanta, GA",
                "desc": (
                    f"Build robust {kw} backend services for our healthcare "
                    f"analytics platform from our Midtown Atlanta office.\n\n"
                    f"Responsibilities:\n"
                    f"• Design and implement RESTful APIs using {kw}\n"
                    f"• Build ETL pipelines processing 10TB+ daily\n"
                    f"• Ensure HIPAA compliance in all data handling\n"
                    f"• Optimize PostgreSQL and Elasticsearch queries\n"
                    f"• Write comprehensive unit and integration tests\n\n"
                    f"Requirements: 3+ years {kw}, healthcare or regulated "
                    f"industry experience preferred. Hybrid schedule. "
                    f"Compensation: $130K-$175K + annual bonus + 401(k) match."
                ),
            },
            {
                "title": f"Remote {kw} Full Stack Developer",
                "company": "Distributed Works Inc",
                "location": "Remote — US Anywhere",
                "desc": (
                    f"100%% remote {kw} full stack role. Work from anywhere in "
                    f"the US with our globally distributed team of 60 engineers.\n\n"
                    f"What you'll do:\n"
                    f"• Build features end-to-end using {kw} + Vue.js\n"
                    f"• Deploy to Kubernetes on GCP\n"
                    f"• Participate in async code reviews (no meeting Wednesdays)\n"
                    f"• Contribute to our open-source {kw} libraries\n\n"
                    f"We provide: $2,500 home office stipend, co-working space "
                    f"allowance, quarterly team retreats (last one: Costa Rica). "
                    f"Compensation: $140K-$190K + equity. No geographic pay bands."
                ),
            },
            {
                "title": f"{kw} Research Scientist",
                "company": "Boston Dynamics AI Lab",
                "location": "Boston, MA",
                "desc": (
                    f"Conduct applied {kw} research at our Cambridge/Kendall Square "
                    f"lab, steps from MIT. Publish papers and ship products.\n\n"
                    f"Focus areas:\n"
                    f"• Natural language understanding using {kw}\n"
                    f"• Computer vision and multimodal models\n"
                    f"• Efficient inference on edge devices\n"
                    f"• Human-robot interaction systems\n\n"
                    f"Requirements: PhD in CS/ML/AI (or MS + 4 years research), "
                    f"strong {kw} skills, publication record in top venues "
                    f"(NeurIPS, ICML, ACL, CVPR). Compensation: $170K-$240K + "
                    f"signing bonus + patent bonuses."
                ),
            },
            {
                "title": f"{kw} Infrastructure Engineer",
                "company": "Rocky Mountain Data Co",
                "location": "Denver, CO",
                "desc": (
                    f"Build {kw} data infrastructure from our LoDo Denver office "
                    f"with views of the Rocky Mountains. Ski pass included!\n\n"
                    f"Responsibilities:\n"
                    f"• Design real-time {kw} data pipelines using Kafka + Flink\n"
                    f"• Manage data lake architecture on Snowflake and S3\n"
                    f"• Build monitoring and data quality frameworks\n"
                    f"• Support data scientists with feature engineering tools\n"
                    f"• Optimize batch and streaming workloads\n\n"
                    f"Requirements: 4+ years {kw} data engineering, "
                    f"Spark/Flink experience, SQL expertise, dbt preferred. "
                    f"Hybrid 2 days in office. Comp: $145K-$195K + equity."
                ),
            },
            {
                "title": f"Senior {kw} Mobile Engineer",
                "company": "SoCal App Studio",
                "location": "Los Angeles, CA",
                "desc": (
                    f"Build {kw}-powered mobile applications for entertainment "
                    f"industry clients from our Santa Monica beach office.\n\n"
                    f"What you'll do:\n"
                    f"• Develop cross-platform mobile apps with {kw} backends\n"
                    f"• Implement real-time features (chat, live streaming)\n"
                    f"• Integrate with media APIs and content delivery networks\n"
                    f"• Optimize app performance for 1M+ daily users\n"
                    f"• Collaborate with UX designers on interaction patterns\n\n"
                    f"Requirements: 4+ years mobile development, {kw} backend "
                    f"experience, React Native or Flutter, published apps. "
                    f"Hybrid schedule. Compensation: $155K-$210K + profit sharing."
                ),
            },
            {
                "title": f"{kw} Government Contractor",
                "company": "Beltway Tech Solutions",
                "location": "Washington, DC Metro",
                "desc": (
                    f"Support federal agency modernisation efforts using {kw} "
                    f"from our Arlington, VA office near the Pentagon.\n\n"
                    f"Responsibilities:\n"
                    f"• Modernise legacy systems to cloud-native {kw} architecture\n"
                    f"• Implement FedRAMP-compliant security controls\n"
                    f"• Build CI/CD pipelines for government cloud (GovCloud/IL5)\n"
                    f"• Create technical documentation for ATO packages\n"
                    f"• Participate in agile ceremonies with government stakeholders\n\n"
                    f"Requirements: 3+ years {kw}, active Secret clearance (or "
                    f"ability to obtain), experience with government IT standards. "
                    f"Compensation: $140K-$185K + cleared premium + federal holidays."
                ),
            },
            {
                "title": f"{kw} Startup Engineer",
                "company": "Music City Ventures",
                "location": "Nashville, TN",
                "desc": (
                    f"Employee #8 at a seed-stage {kw} startup disrupting the "
                    f"healthcare staffing industry. Downtown Nashville office.\n\n"
                    f"What you'll do:\n"
                    f"• Build the {kw} MVP from the ground up\n"
                    f"• Make foundational technology and architecture decisions\n"
                    f"• Wear multiple hats: backend, frontend, infrastructure\n"
                    f"• Interview and hire the next 5 engineers\n"
                    f"• Work directly with founders and early customers\n\n"
                    f"Requirements: 3+ years {kw}, startup experience preferred, "
                    f"comfort with ambiguity, full-stack mindset. "
                    f"Compensation: $120K-$150K + 0.5-1.5%% equity. "
                    f"Nashville — no state income tax, incredible food scene."
                ),
            },
            {
                "title": f"{kw} Fintech Engineer",
                "company": "Liberty Financial Tech",
                "location": "Philadelphia, PA",
                "desc": (
                    f"Build next-generation {kw} payment processing systems "
                    f"from our Center City Philadelphia office near Rittenhouse Square.\n\n"
                    f"Responsibilities:\n"
                    f"• Implement {kw} microservices for real-time payment processing\n"
                    f"• Design fraud detection algorithms handling $500M+ daily\n"
                    f"• Ensure PCI-DSS Level 1 compliance across all services\n"
                    f"• Build merchant-facing APIs and webhook systems\n"
                    f"• Optimize transaction throughput and settlement times\n\n"
                    f"Requirements: 4+ years {kw}, payments or fintech experience, "
                    f"strong security mindset, event-driven architecture. "
                    f"Hybrid 3/2 schedule. Compensation: $155K-$210K + annual bonus."
                ),
            },
            {
                "title": f"{kw} Biotech Developer",
                "company": "Genome Dynamics",
                "location": "San Diego, CA",
                "desc": (
                    f"Apply {kw} to genomics and drug discovery at our Torrey Pines "
                    f"campus adjacent to UC San Diego and the Salk Institute.\n\n"
                    f"What you'll do:\n"
                    f"• Build {kw} pipelines for DNA/RNA sequence analysis\n"
                    f"• Develop ML models for protein structure prediction\n"
                    f"• Create data visualisation dashboards for researchers\n"
                    f"• Manage petabyte-scale genomics data on AWS\n"
                    f"• Collaborate with PhD scientists on research projects\n\n"
                    f"Requirements: 3+ years {kw}, bioinformatics or computational "
                    f"biology background preferred, experience with large datasets. "
                    f"On-site. Compensation: $145K-$195K + publication bonuses."
                ),
            },
            {
                "title": f"Remote {kw} Contract Developer",
                "company": "Global Freelance Network",
                "location": "Remote — Worldwide",
                "desc": (
                    f"6-month contract with extension potential. Work from anywhere "
                    f"in the world on {kw} projects for Fortune 500 clients.\n\n"
                    f"Current project:\n"
                    f"• Rebuild a legacy {kw} monolith into microservices\n"
                    f"• Migrate 5TB database with zero downtime\n"
                    f"• Implement event sourcing and CQRS patterns\n"
                    f"• Set up automated testing and deployment pipelines\n\n"
                    f"Requirements: 5+ years {kw}, strong self-management skills, "
                    f"experience working across time zones, excellent English. "
                    f"Rate: $80-$120/hour depending on experience. "
                    f"Flexible hours — overlap 4 hours with US Eastern required."
                ),
            },
            {
                "title": f"{kw} Automotive Engineer",
                "company": "Motor City Robotics",
                "location": "Detroit, MI",
                "desc": (
                    f"Develop {kw} software for autonomous vehicle systems at "
                    f"our Corktown Detroit R&D centre near Michigan Central Station.\n\n"
                    f"Responsibilities:\n"
                    f"• Build {kw} modules for sensor fusion and path planning\n"
                    f"• Implement real-time processing with sub-10ms latency\n"
                    f"• Develop simulation environments for AV testing\n"
                    f"• Integrate with ROS2 and vehicle CAN bus systems\n"
                    f"• Validate software against automotive safety standards (ISO 26262)\n\n"
                    f"Requirements: 4+ years {kw}, C++ also helpful, experience with "
                    f"robotics or autonomous systems, real-time computing. "
                    f"On-site with test track access. Compensation: $150K-$200K + bonus."
                ),
            },
            {
                "title": f"{kw} EdTech Developer",
                "company": "Great Lakes Learning",
                "location": "Minneapolis, MN",
                "desc": (
                    f"Build {kw} applications that help 2M+ students learn more "
                    f"effectively. Our North Loop Minneapolis office overlooks the river.\n\n"
                    f"What you'll do:\n"
                    f"• Develop adaptive learning algorithms using {kw}\n"
                    f"• Build real-time collaboration features for virtual classrooms\n"
                    f"• Create accessible UIs meeting WCAG 2.1 AA standards\n"
                    f"• Implement analytics dashboards for teachers and administrators\n"
                    f"• Integrate with LMS platforms (Canvas, Blackboard)\n\n"
                    f"Requirements: 3+ years {kw}, passion for education, "
                    f"accessibility experience, React frontend skills helpful. "
                    f"Hybrid schedule. Compensation: $125K-$165K + education benefits."
                ),
            },
            {
                "title": f"Senior {kw} Engineer — Gaming",
                "company": "Emerald City Games",
                "location": "Portland, OR",
                "desc": (
                    f"Build {kw} backend services for multiplayer games with "
                    f"500K+ concurrent players from our Pearl District Portland studio.\n\n"
                    f"Responsibilities:\n"
                    f"• Design {kw} game server architecture for real-time multiplayer\n"
                    f"• Implement matchmaking, leaderboards, and social features\n"
                    f"• Build analytics pipelines for player behaviour data\n"
                    f"• Optimize for low latency across global server regions\n"
                    f"• Manage live operations during game launches\n\n"
                    f"Requirements: 4+ years {kw}, game industry experience preferred, "
                    f"real-time networking, Redis/DynamoDB, WebSocket/gRPC. "
                    f"Flex Fridays (half day). Compensation: $145K-$195K + game royalties."
                ),
            },
            {
                "title": f"{kw} Energy Sector Developer",
                "company": "Gulf Coast Energy Tech",
                "location": "Houston, TX",
                "desc": (
                    f"Modernise {kw} systems for one of the largest energy "
                    f"companies in North America. Downtown Houston Galleria office.\n\n"
                    f"What you'll do:\n"
                    f"• Build {kw} applications for real-time energy grid monitoring\n"
                    f"• Develop predictive maintenance models for equipment\n"
                    f"• Create dashboards for trading floor operations\n"
                    f"• Implement IoT data ingestion from 50,000+ field sensors\n"
                    f"• Migrate legacy SCADA systems to modern {kw} stack\n\n"
                    f"Requirements: 4+ years {kw}, experience with time-series data, "
                    f"IoT protocols (MQTT/OPC-UA), energy sector knowledge a plus. "
                    f"Compensation: $150K-$200K + annual bonus + relocation package."
                ),
            },
            {
                "title": f"{kw} Developer — Remote Canada",
                "company": "Northern Lights Software",
                "location": "Remote — Canada",
                "desc": (
                    f"100%% remote position for Canadian residents. Join a distributed "
                    f"team of 30 {kw} engineers building SaaS tools for small businesses.\n\n"
                    f"Responsibilities:\n"
                    f"• Develop and maintain {kw} REST APIs and GraphQL services\n"
                    f"• Build integrations with Shopify, QuickBooks, and Stripe\n"
                    f"• Implement multi-tenant architecture patterns\n"
                    f"• Write automated tests with 90%%+ code coverage target\n"
                    f"• Participate in biweekly sprint planning and retros\n\n"
                    f"Requirements: 3+ years {kw}, experience with SaaS products, "
                    f"bilingual English/French is a bonus but not required. "
                    f"Compensation: CAD $110K-$150K + RRSP matching + health benefits."
                ),
            },
        ]

        # If user specified a location, override the first few results
        # to include that location for relevance
        if location and location.lower() not in ("remote", "anywhere", ""):
            for i in range(min(3, len(templates))):
                templates[i]["location"] = location

        results = []
        for i, t in enumerate(templates[:max_results]):
            job_loc = t.get("location", location or "Remote")
            results.append({
                "source": "indeed",
                "external_id": BaseScraper.make_id(t["title"], t["company"], job_loc),
                "title": t["title"],
                "company": t["company"],
                "location": job_loc,
                "url": f"https://www.indeed.com/viewjob?demo={i}",
                "description": t["desc"],
            })

        log.info("Indeed demo: generated %d results for '%s'", len(results), kw)
        return results
