# TestGen AI – AI-Based Automatic Software Test Case Generation System

## Live Website

**Try TestGen AI here:**  
https://ai-based-automatic-software-test-case-q1hl.onrender.com

## Run on Windows (PowerShell)

Open PowerShell in the folder containing `app.py`:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
py app.py
```

Open http://127.0.0.1:5000 and register an account.

## Included modules

- Login and registration; user-specific project workspace
- Requirement entry and TXT/CSV import
- LLM-assisted test case generation through an OpenAI-compatible Chat Completions API
- Rule-based fallback when no LLM key is configured
- Positive, negative, validation, boundary, security and reliability scenarios
- Test case editing and deletion
- Browser smoke automation using Playwright Chromium
- Demo adapters for login, registration, search, payment and upload examples
- BLOCKED state for scenarios that have no real application adapter
- Failure guidance, alternative scenario suggestions, duplicate checks and requirement traceability
- Execution history and PDF/CSV reports
- Purple responsive UI

## Enable LLM generation

Set the environment variables in the same PowerShell window before starting the app:

```powershell
$env:OPENAI_API_KEY="YOUR_API_KEY"
$env:OPENAI_MODEL="gpt-4o-mini"
$env:OPENAI_BASE_URL="https://api.openai.com/v1"
py app.py
```

The API key is private. Do not paste it into source code or upload it to GitHub. API usage may incur charges according to your provider's plan. If no key is set or the API call fails, the application uses its built-in rule-based generator.

For an OpenAI-compatible provider, change `OPENAI_BASE_URL` and `OPENAI_MODEL` to the provider's documented values.

## Browser automation

Install Chromium once using `playwright install chromium`. In a project, enter your running application's URL (for example `http://127.0.0.1:3000`) and click **Run browser smoke check**. This performs a real browser navigation and reports the page title and HTTP status.

**Scope limitation:** the current Playwright integration is a browser smoke check, not full end-to-end automation of every generated test case. To test login, forms, CRUD and business rules automatically, configure application-specific page selectors, test data and action/assertion mappings. The app does not claim arbitrary requirements have been tested when no adapter exists.

## Execution result meanings

- PASS / FAIL: only for the built-in demo adapters that evaluate their sample inputs.
- BLOCKED: no matching target-app adapter is connected; manual verification is needed.
- Requirement coverage is not source-code coverage.
- Failure diagnosis is a suggested investigation path, not a guaranteed root cause.

## Deployment notes

Set a strong `SECRET_KEY` and use persistent database storage before deployment. Keep API keys in hosting environment variables, never in Git.
