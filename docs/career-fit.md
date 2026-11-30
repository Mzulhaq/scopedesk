# ScopeDesk career fit

ScopeDesk is a Python backend portfolio project about authorization in a shared service. RelayQueue covers webhook reliability, BatchGuard covers ETL and data quality, TraceFind covers search and relevance evaluation, PixelProof covers applied ML, and StockHold covers inventory transactions. ScopeDesk adds a distinct problem to that portfolio. Two customers use the same API and database, and each request must stay within the tenant and role bound to its credential.

## Skills to demonstrate

- **API design and authorization.** Use FastAPI to enforce viewer, editor, and admin permissions. Derive tenant identity from the API key and apply it to ticket reads, writes, and audit queries. Explain which requests return 401, 403, or 404, including why a foreign ticket and a missing ticket get the same response.
- **Relational data and concurrency.** Use SQLAlchemy Core with SQLite and PostgreSQL. Require an `If-Match` version for updates and deletes, then write the audit event in the same transaction as the change. Show how competing requests and a failed audit write affect the stored data.
- **Testing and delivery.** Use pytest to exercise credential expiry and revocation, role permissions, tenant isolation, and transaction rollback. Use Git and CI to make the checks repeatable across environments.

## Employer references

Reviewed November 30, 2026. The connections below are based on the skills and duties in the postings. Each posting has its own location and eligibility requirements.

- **Capgemini, Junior Python Developer (Iași, Romania).** The closest match for backend fundamentals. The role lists Python, REST, relational databases, Git, testing, and documentation. FastAPI, pytest, and exposure to Docker or CI/CD are advantages. The posting asks for at least two years of IT experience, including one year of hands-on Python development, plus French and English. [Capgemini careers](https://careers.capgemini.com/job/Iasi-Junior-Python-Developer/1427338033/)
- **SimplifyNext, AI Engineer (Graduate) (Singapore).** The posting welcomes graduates and lists a relevant bachelor’s degree and zero to three years of AI development experience. It asks for Python and ML fundamentals, including evaluation, and values Git and REST familiarity. ScopeDesk contributes API engineering evidence, while PixelProof and TraceFind provide examples of ML and retrieval evaluation. The application asks about Singapore work status. [SimplifyNext careers](https://job-boards.greenhouse.io/simplifynext/jobs/4996764007)
- **InstaLILY, Software Engineer, Full Stack (New York or San Francisco).** A reference for skills used in a more experienced role. The listed stack includes Python, FastAPI, SQLAlchemy, PostgreSQL, and Docker. Minimum qualifications include four to eight years of software engineering experience, production full-stack delivery, and experience shipping LLM systems. ScopeDesk covers the backend service portion of that stack. [InstaLILY careers](https://job-boards.greenhouse.io/instalilyai/jobs/4261595009/)
