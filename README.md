# TruCortex + Bloomfire — ManCom Interactive Demo

Governed enterprise knowledge, **GuardLLM** PII protection, **RoleShield** live slide/section filtering, **Cross-Functional Impact & Conflict Radar**, and **SchemaLens** (Data Map + Safe Spark SQL) built for TransUnion CIBIL on 100% free-tier infrastructure (**Streamlit Community Cloud + Supabase + Groq API**).

## Architecture Overview

- **AI Brain Adapter (`services/ai_client.py`):** Routes LLM calls through Groq (`llama-3.3-70b-versatile` & `llama-3.1-8b-instant`) so swapping to Bloomfire Synapse AI in production changes only one file.
- **Role-Gated Storage & Retrieval (`sql/schema.sql`):** PostgreSQL Row Level Security (RLS) + `pgvector` (`BAAI/bge-small-en-v1.5`, 384-dim via FastEmbed) + private Supabase Storage bucket `trucortex-docs` (`io.BytesIO` only—zero local disk persistence).
- **GuardLLM (`services/guardllm.py`):** Deterministic Indian PII shield (PAN, Aadhaar, Phone, Email) supporting `Mask` and `Block` modes with zero raw PII logged to `audit_logs`.
- **RoleShield (`services/roleshield.py`):** Stores one master PPTX/PDF and strips `[INTERNAL_ALGO]` / `[BACKEND_API]` / `[TECH-ONLY]` slides live in memory per role.
- **SchemaLens (`services/schemalens.py`):** Parses owner-approved Excel Data Dictionaries (`openpyxl`) with **Join Check** warnings on `1:N` joins, Plain English → Safe Spark SQL, and Legacy Script Audit.

## Quickstart Setup

### 1. Provision Supabase (Free Tier)
1. Create a new Supabase project.
2. Open **Supabase → SQL Editor**, paste [`sql/schema.sql`](sql/schema.sql), and execute it (creates tables, HNSW `pgvector` index, RLS policies, `match_documents_rls` RPC, and private bucket `trucortex-docs`).

### 2. Configure Secrets Locally
```bash
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
```
Fill in `GROQ_API_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY`. Never commit `.streamlit/secrets.toml`.

### 3. Install Dependencies & Seed Demo Data
```bash
pip install -r requirements.txt
python scripts/seed_demo.py
```

### 4. Run Locally
```bash
streamlit run app.py
```

### 5. Deploy to Streamlit Community Cloud
1. Push repository to GitHub (ensuring `.streamlit/secrets.toml` is gitignored).
2. Create a new Streamlit Community Cloud app pointing to `app.py`.
3. Paste your `GROQ_API_KEY`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, and `SUPABASE_SERVICE_ROLE_KEY` into **App Settings → Secrets**.
