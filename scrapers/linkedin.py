"""
linkedin.py
LinkedIn job scraper. Attempts live scrape, falls back to demo data.
"""

import asyncio
from typing import Any, Dict, List
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from scrapers.base import BaseScraper
from utils.logger import get_logger

log = get_logger(__name__)


class LinkedInScraper(BaseScraper):
    source_name = "linkedin"
    _BASE = "https://www.linkedin.com/jobs/search"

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
            log.info("LinkedIn: using demo results (live scrape unavailable)")
            jobs = self._generate_demo_results(keywords, location, max_results)

        return jobs

    async def _try_live_scrape(
        self,
        keywords: List[str],
        location: str,
        max_results: int,
    ) -> List[Dict[str, Any]]:
        """Attempt to scrape LinkedIn's public guest jobs page."""
        query = quote_plus(" ".join(keywords))
        loc = quote_plus(location) if location else ""
        url = f"{self._BASE}?keywords={query}&location={loc}"
        log.info("LinkedIn: attempting live scrape: %s", url)

        try:
            async with httpx.AsyncClient(
                timeout=10,
                follow_redirects=True,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    )
                },
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "html.parser")
            cards = soup.select(
                "div.base-card, div.job-search-card, li.result-card"
            )

            if not cards:
                log.info("LinkedIn: no job cards found in HTML (likely blocked)")
                return []

            jobs = []
            for card in cards[:max_results]:
                title_el = card.select_one(
                    "h3.base-search-card__title, span.sr-only"
                )
                company_el = card.select_one(
                    "h4.base-search-card__subtitle, a.hidden-nested-link"
                )
                location_el = card.select_one(
                    "span.job-search-card__location"
                )
                link_el = card.select_one(
                    "a.base-card__full-link, a.result-card__full-card-link"
                )

                title = title_el.get_text(strip=True) if title_el else "Unknown"
                company = company_el.get_text(strip=True) if company_el else "Unknown"
                loc_text = location_el.get_text(strip=True) if location_el else ""
                href = link_el["href"] if link_el and link_el.get("href") else ""

                jobs.append({
                    "source": self.source_name,
                    "external_id": self.make_id(title, company, loc_text),
                    "title": title,
                    "company": company,
                    "location": loc_text,
                    "url": href,
                    "description": f"{title} at {company}. Location: {loc_text}.",
                })

            log.info("LinkedIn: live scrape returned %d jobs", len(jobs))
            return jobs

        except Exception as exc:
            log.info("LinkedIn: live scrape failed (%s: %s)", type(exc).__name__, exc)
            return []

    @staticmethod
    def _generate_demo_results(
        keywords: List[str], location: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Generate realistic LinkedIn-style demo job listings."""
        kw = " ".join(keywords) if keywords else "Software"
        loc = location or "Remote"

        templates = [
            {
                "title": f"Engineering Manager — {kw}",
                "company": "LinkedIn Demo Corp",
                "desc": (
                    f"Lead a team of 10+ {kw} engineers building next-generation "
                    f"distributed systems. You will define technical vision, drive "
                    f"execution, and grow your team's capabilities. Requirements: "
                    f"7+ years {kw} experience, 3+ years people management, track "
                    f"record of delivering large-scale projects. Experience with "
                    f"agile at scale (SAFe/LeSS) preferred.\n\n"
                    f"What you'll do:\n"
                    f"• Set technical direction for the {kw} platform\n"
                    f"• Hire, mentor, and develop engineers\n"
                    f"• Partner with Product and Design on roadmap\n"
                    f"• Drive engineering excellence and best practices\n\n"
                    f"Benefits: Equity package, $180K-$250K base, unlimited PTO."
                ),
            },
            {
                "title": f"Staff {kw} Engineer",
                "company": "CloudNative Ltd",
                "desc": (
                    f"Staff-level {kw} engineer to drive technical strategy across "
                    f"multiple product teams. You will design systems that handle "
                    f"millions of requests per second with sub-100ms latency.\n\n"
                    f"Requirements:\n"
                    f"• 8+ years professional {kw} experience\n"
                    f"• Deep expertise in distributed systems and {kw}\n"
                    f"• Experience designing APIs consumed by 100+ engineers\n"
                    f"• Published technical writing or conference talks preferred\n"
                    f"• Track record of leading cross-team technical initiatives\n\n"
                    f"Tech stack: {kw}, Kubernetes, gRPC, PostgreSQL, Redis, Kafka.\n"
                    f"Compensation: $200K-$300K + equity."
                ),
            },
            {
                "title": f"Senior {kw} Data Scientist",
                "company": "AI Innovations Inc",
                "desc": (
                    f"Apply {kw} and advanced machine learning to solve complex "
                    f"business problems at scale. You will build models that directly "
                    f"impact revenue and user experience for 50M+ users.\n\n"
                    f"Responsibilities:\n"
                    f"• Design and implement ML pipelines using {kw}\n"
                    f"• Conduct A/B tests and statistical analyses\n"
                    f"• Collaborate with engineering to productionize models\n"
                    f"• Present findings to executive leadership\n\n"
                    f"Requirements: PhD or MS in quantitative field, 5+ years "
                    f"experience with {kw}, TensorFlow/PyTorch, and SQL. "
                    f"Experience with NLP and recommendation systems a plus."
                ),
            },
            {
                "title": f"{kw} Platform Engineer",
                "company": "ScaleUp Technologies",
                "desc": (
                    f"Build the internal {kw} platform used by 200+ engineers daily. "
                    f"Focus on developer experience, deployment automation, and "
                    f"infrastructure reliability.\n\n"
                    f"You will:\n"
                    f"• Design and maintain CI/CD pipelines for {kw} services\n"
                    f"• Build internal tools that accelerate development velocity\n"
                    f"• Implement observability (metrics, logging, tracing)\n"
                    f"• Manage Kubernetes clusters and cloud infrastructure\n\n"
                    f"Requirements: 4+ years {kw}, strong DevOps skills, "
                    f"experience with Terraform, Docker, AWS/GCP. "
                    f"Compensation: $160K-$220K + equity + benefits."
                ),
            },
            {
                "title": f"Principal {kw} Developer",
                "company": "Enterprise Solutions Group",
                "desc": (
                    f"Principal-level {kw} role driving architecture decisions "
                    f"across three product lines generating $100M+ annual revenue.\n\n"
                    f"Responsibilities:\n"
                    f"• Define long-term technical strategy for {kw} systems\n"
                    f"• Lead design reviews and architectural decision records\n"
                    f"• Mentor staff and senior engineers across the organization\n"
                    f"• Represent engineering in customer and partner meetings\n"
                    f"• Evaluate build-vs-buy decisions for critical components\n\n"
                    f"Requirements: 10+ years {kw} experience, demonstrated "
                    f"impact at the organizational level, excellent communication. "
                    f"Previous principal/distinguished engineer title preferred."
                ),
            },
            {
                "title": f"{kw} Product Manager",
                "company": "ProductFirst Inc",
                "desc": (
                    f"Drive {kw} product strategy and roadmap for our flagship "
                    f"developer tools platform used by 10,000+ companies.\n\n"
                    f"What you'll do:\n"
                    f"• Define product vision and quarterly OKRs\n"
                    f"• Conduct user research and competitive analysis\n"
                    f"• Write detailed product specs and user stories\n"
                    f"• Prioritize backlog with engineering and design\n"
                    f"• Analyze metrics and drive product-led growth\n\n"
                    f"Requirements: 5+ years product management, technical "
                    f"background in {kw}, experience with B2B SaaS, data-driven "
                    f"decision making. MBA or CS degree preferred."
                ),
            },
            {
                "title": f"Senior {kw} Security Engineer",
                "company": "SecureNet Global",
                "desc": (
                    f"Protect our {kw} systems and 20M user accounts from "
                    f"evolving security threats. You will build security into "
                    f"every layer of our technology stack.\n\n"
                    f"Responsibilities:\n"
                    f"• Conduct security architecture reviews for {kw} services\n"
                    f"• Implement authentication, authorization, and encryption\n"
                    f"• Lead incident response and post-mortem processes\n"
                    f"• Build automated vulnerability scanning pipelines\n"
                    f"• Train engineering teams on secure coding practices\n\n"
                    f"Requirements: 5+ years security engineering, {kw} expertise, "
                    f"CISSP/CEH certification, experience with OWASP Top 10, "
                    f"penetration testing, and compliance (SOC2, GDPR)."
                ),
            },
            {
                "title": f"{kw} Technical Writer",
                "company": "DocuTech Solutions",
                "desc": (
                    f"Create world-class technical documentation for our {kw} "
                    f"platform, APIs, and SDKs used by thousands of developers.\n\n"
                    f"What you'll do:\n"
                    f"• Write API references, tutorials, and integration guides\n"
                    f"• Build interactive code samples in {kw}\n"
                    f"• Maintain documentation-as-code in Git repositories\n"
                    f"• Conduct documentation usability studies\n"
                    f"• Collaborate with engineering on release notes\n\n"
                    f"Requirements: 3+ years technical writing, ability to read "
                    f"and write {kw} code, experience with docs-as-code tools "
                    f"(Sphinx, MkDocs, Docusaurus). Portfolio required."
                ),
            },
            {
                "title": f"{kw} Solutions Architect",
                "company": "CloudBridge Consulting",
                "desc": (
                    f"Design and implement {kw} solutions for enterprise clients "
                    f"across financial services, healthcare, and technology sectors.\n\n"
                    f"Responsibilities:\n"
                    f"• Lead technical discovery workshops with clients\n"
                    f"• Design scalable {kw} architectures for complex requirements\n"
                    f"• Create proof-of-concept implementations\n"
                    f"• Present technical proposals to C-level stakeholders\n"
                    f"• Support pre-sales with technical expertise\n\n"
                    f"Requirements: 6+ years {kw} development, 2+ years in a "
                    f"client-facing architecture role, cloud certifications "
                    f"(AWS SA Pro / GCP PCA), excellent presentation skills. "
                    f"Travel up to 25%. Compensation: $170K-$230K + bonus."
                ),
            },
            {
                "title": f"{kw} UX Engineer",
                "company": "DesignHub Interactive",
                "desc": (
                    f"Bridge the gap between design and engineering by building "
                    f"beautiful, accessible user interfaces for our {kw} platform.\n\n"
                    f"What you'll do:\n"
                    f"• Implement pixel-perfect UIs from Figma designs\n"
                    f"• Build and maintain a shared component library\n"
                    f"• Ensure WCAG 2.1 AA accessibility compliance\n"
                    f"• Optimize frontend performance and Core Web Vitals\n"
                    f"• Conduct usability testing with real users\n\n"
                    f"Requirements: 3+ years frontend development, {kw} backend "
                    f"experience, proficiency in React/TypeScript, CSS mastery, "
                    f"eye for design, accessibility expertise."
                ),
            },
            {
                "title": f"Senior {kw} Backend Engineer",
                "company": "FinScale Systems",
                "desc": (
                    f"Build high-performance {kw} backend services for our "
                    f"financial technology platform processing $2B+ daily.\n\n"
                    f"You will:\n"
                    f"• Design and implement {kw} microservices\n"
                    f"• Optimize database queries and caching layers\n"
                    f"• Implement event-driven architectures with Kafka\n"
                    f"• Ensure PCI-DSS compliance in all services\n"
                    f"• Participate in on-call rotation (1 week per month)\n\n"
                    f"Requirements: 5+ years {kw}, strong SQL and NoSQL skills, "
                    f"experience with high-throughput systems, financial services "
                    f"background preferred. Compensation: $175K-$240K + equity."
                ),
            },
            {
                "title": f"{kw} Machine Learning Engineer",
                "company": "DeepTech AI Labs",
                "desc": (
                    f"Deploy and optimize ML models in production using {kw}. "
                    f"You will bridge research and engineering, turning prototype "
                    f"models into reliable, scalable services.\n\n"
                    f"Responsibilities:\n"
                    f"• Build ML inference pipelines using {kw}\n"
                    f"• Implement model monitoring and drift detection\n"
                    f"• Optimize model serving for latency and throughput\n"
                    f"• Design feature stores and training pipelines\n"
                    f"• Collaborate with research scientists on new models\n\n"
                    f"Requirements: 4+ years {kw}, MLOps experience, "
                    f"PyTorch/TensorFlow, Kubernetes, feature engineering. "
                    f"MS in CS or related field preferred."
                ),
            },
            {
                "title": f"{kw} Machine Learning Engineer",
                "company": "DeepTech AI Labs",
                "desc": (
                    f"Deploy and optimize ML models in production using {kw}. "
                    f"You will bridge research and engineering, turning prototype "
                    f"models into reliable, scalable services.\n\n"
                    f"Responsibilities:\n"
                    f"• Build ML inference pipelines using {kw}\n"
                    f"• Implement model monitoring and drift detection\n"
                    f"• Optimize model serving for latency and throughput\n"
                    f"• Design feature stores and training pipelines\n"
                    f"• Collaborate with research scientists on new models\n\n"
                    f"Requirements: 4+ years {kw}, MLOps experience, "
                    f"PyTorch/TensorFlow, Kubernetes, feature engineering. "
                    f"MS in CS or related field preferred."
                ),
            },
            {
                "title": f"{kw} Site Reliability Engineer",
                "company": "UptimeFirst Systems",
                "desc": (
                    f"Ensure 99.99%% uptime for our {kw} platform serving "
                    f"5M+ daily active users across 40 countries.\n\n"
                    f"Responsibilities:\n"
                    f"• Design and implement SLOs, SLIs, and error budgets\n"
                    f"• Build automated incident detection and remediation\n"
                    f"• Conduct chaos engineering experiments\n"
                    f"• Optimize infrastructure costs (currently $2M/month)\n"
                    f"• Lead post-incident reviews and drive reliability improvements\n\n"
                    f"Requirements: 5+ years SRE or DevOps, strong {kw} skills, "
                    f"Kubernetes, Prometheus/Grafana, Terraform, on-call experience. "
                    f"Compensation: $165K-$225K + equity + on-call stipend."
                ),
            },
            {
                "title": f"VP of {kw} Engineering",
                "company": "GrowthStage Ventures",
                "desc": (
                    f"Executive leadership role overseeing 50+ engineers across "
                    f"four {kw} teams at a Series C startup ($80M raised).\n\n"
                    f"Responsibilities:\n"
                    f"• Define engineering strategy and technical roadmap\n"
                    f"• Scale the {kw} engineering organization from 50 to 100+\n"
                    f"• Establish engineering culture, processes, and standards\n"
                    f"• Partner with CEO, CPO, and CTO on company strategy\n"
                    f"• Own engineering budget and vendor relationships\n"
                    f"• Drive diversity, equity, and inclusion initiatives\n\n"
                    f"Requirements: 12+ years in {kw} engineering, 5+ years "
                    f"managing managers, experience scaling engineering orgs, "
                    f"startup experience preferred. Comp: $250K-$350K + equity."
                ),
            },
            {
                "title": f"{kw} Developer Advocate",
                "company": "DevRel Hub",
                "desc": (
                    f"Be the public face of our {kw} developer platform. "
                    f"Inspire and support a community of 100,000+ developers.\n\n"
                    f"What you'll do:\n"
                    f"• Create technical content: blogs, videos, tutorials\n"
                    f"• Speak at conferences and meetups worldwide\n"
                    f"• Build sample applications and demos using {kw}\n"
                    f"• Gather developer feedback and relay to product team\n"
                    f"• Manage community forums and social media presence\n"
                    f"• Contribute to open-source {kw} projects\n\n"
                    f"Requirements: 3+ years {kw} development, public speaking "
                    f"experience, strong writing skills, active GitHub/blog. "
                    f"Travel up to 30%%. Compensation: $140K-$190K + benefits."
                ),
            },
            {
                "title": f"{kw} Curriculum Developer",
                "company": "EduTech Academy",
                "desc": (
                    f"Design and build world-class {kw} training courses for "
                    f"our online learning platform with 500,000+ students.\n\n"
                    f"Responsibilities:\n"
                    f"• Create project-based {kw} courses for all skill levels\n"
                    f"• Develop hands-on labs, quizzes, and assessments\n"
                    f"• Record video lessons and live coding sessions\n"
                    f"• Update content to reflect latest {kw} best practices\n"
                    f"• Analyze student performance data to improve courses\n\n"
                    f"Requirements: 5+ years {kw} experience, teaching or "
                    f"mentoring experience, excellent communication skills, "
                    f"experience creating educational content. Part-time OK."
                ),
            },
            {
                "title": f"Senior {kw} Embedded Engineer",
                "company": "IoT Dynamics Corp",
                "desc": (
                    f"Develop {kw} firmware and software for next-generation "
                    f"IoT devices deployed in industrial environments.\n\n"
                    f"Responsibilities:\n"
                    f"• Write efficient {kw} code for resource-constrained devices\n"
                    f"• Design communication protocols (MQTT, CoAP, BLE)\n"
                    f"• Implement OTA update mechanisms\n"
                    f"• Optimize power consumption and memory usage\n"
                    f"• Collaborate with hardware engineers on board bring-up\n\n"
                    f"Requirements: 5+ years embedded development, {kw} "
                    f"proficiency, experience with RTOS, hardware debugging "
                    f"tools (oscilloscope, logic analyzer), C/C++ also helpful. "
                    f"Compensation: $150K-$200K + benefits."
                ),
            },
            {
                "title": f"{kw} Open Source Maintainer",
                "company": "OpenCore Foundation",
                "desc": (
                    f"Full-time maintainer for a popular open-source {kw} "
                    f"framework with 50,000+ GitHub stars and 2,000+ contributors.\n\n"
                    f"What you'll do:\n"
                    f"• Review and merge community pull requests\n"
                    f"• Triage issues and manage release cycles\n"
                    f"• Write RFCs for major {kw} framework changes\n"
                    f"• Maintain documentation and migration guides\n"
                    f"• Represent the project at conferences\n"
                    f"• Mentor new contributors and grow the community\n\n"
                    f"Requirements: Deep {kw} expertise, open-source contribution "
                    f"history, experience with large codebases, strong written "
                    f"communication. Fully remote. Compensation: $160K-$210K."
                ),
            },
            {
                "title": f"{kw} Performance Engineer",
                "company": "SpeedScale Inc",
                "desc": (
                    f"Optimize the performance of {kw} applications handling "
                    f"100,000+ requests per second with p99 latency under 50ms.\n\n"
                    f"Responsibilities:\n"
                    f"• Profile and optimize {kw} application hot paths\n"
                    f"• Design and run load tests and benchmarks\n"
                    f"• Implement caching strategies and connection pooling\n"
                    f"• Analyze flame graphs and memory allocation patterns\n"
                    f"• Establish performance budgets and regression testing\n\n"
                    f"Requirements: 4+ years {kw} development with a focus on "
                    f"performance, experience with profiling tools, database "
                    f"optimization, caching (Redis/Memcached). Strong analytical "
                    f"mindset. Compensation: $155K-$215K + equity."
                ),
            },
        ]

        results = []
        for i, t in enumerate(templates[:max_results]):
            results.append({
                "source": "linkedin",
                "external_id": BaseScraper.make_id(t["title"], t["company"], loc),
                "title": t["title"],
                "company": t["company"],
                "location": loc,
                "url": f"https://www.linkedin.com/jobs/view/demo-{i}",
                "description": t["desc"],
            })

        log.info("LinkedIn demo: generated %d results for '%s'", len(results), kw)
        return results
