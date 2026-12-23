import os,io,csv,sqlite3,re,json,urllib.request
from datetime import datetime
from functools import wraps
from flask import Flask,render_template,request,redirect,url_for,session,flash,send_file,abort
from werkzeug.security import generate_password_hash,check_password_hash
ROOT=os.path.dirname(os.path.abspath(__file__)); DB=os.path.join(ROOT,"app.db")
app=Flask(__name__); app.secret_key=os.environ.get("SECRET_KEY","local-dev-secret-change-before-deploy")
app.config.update(SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE="Lax")
def conn():
 c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; c.execute("PRAGMA foreign_keys=ON"); return c
def init():
 with conn() as c:
  c.executescript("""
  CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL);
  CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,user_id INTEGER NOT NULL,name TEXT NOT NULL,description TEXT,FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE);
  CREATE TABLE IF NOT EXISTS requirements(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL,text TEXT NOT NULL,FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE);
  CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY,project_id INTEGER NOT NULL,req_id INTEGER,title TEXT,category TEXT,input_json TEXT,expected TEXT,steps TEXT,FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE);
  CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY,project_id INTEGER,total INTEGER,passed INTEGER,failed INTEGER,duplicates INTEGER,coverage REAL,created TEXT,results TEXT,FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE);
  CREATE TABLE IF NOT EXISTS case_versions(id INTEGER PRIMARY KEY,case_id INTEGER,project_id INTEGER,title TEXT,expected TEXT,steps TEXT,version INTEGER,changed TEXT,FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE);

  """)

def llm_generate_requirement(reqid, requirement):
 """Optional OpenAI-compatible LLM. Returns None when not configured/unavailable."""
 api_key=os.environ.get("OPENAI_API_KEY","").strip()
 if not api_key: return None
 base=os.environ.get("OPENAI_BASE_URL","https://api.openai.com/v1").rstrip("/")
 model=os.environ.get("OPENAI_MODEL","gpt-4o-mini")
 prompt={
  "requirement":requirement,
  "instruction":"Create 8 to 12 useful software test cases. Include positive, negative, validation, boundary, security and reliability where relevant. Do not invent application-specific selectors or claim execution. Return ONLY valid JSON array. Each object must contain title, category, input (JSON object), expected, steps."
 }
 payload={"model":model,"temperature":0.2,"messages":[
  {"role":"system","content":"You are a careful senior QA test analyst. Generate precise, requirement-traceable test scenarios. Output valid JSON only."},
  {"role":"user","content":json.dumps(prompt,ensure_ascii=False)}
 ]}
 req=urllib.request.Request(base+"/chat/completions",data=json.dumps(payload).encode("utf-8"),
  headers={"Authorization":"Bearer "+api_key,"Content-Type":"application/json"},method="POST")
 try:
  with urllib.request.urlopen(req,timeout=45) as response: data=json.loads(response.read().decode("utf-8"))
  content=data["choices"][0]["message"]["content"].strip()
  content=re.sub(r"^```(?:json)?\s*|\s*```$","",content,flags=re.I)
  parsed=json.loads(content)
  if not isinstance(parsed,list): return None
  out=[]
  for item in parsed[:15]:
   if not all(k in item for k in ("title","category","expected","steps")): continue
   inp=item.get("input",{})
   if not isinstance(inp,dict): inp={"scenario":str(inp)}
   out.append((reqid,str(item["title"])[:240],str(item["category"])[:40],json.dumps(inp,ensure_ascii=False),str(item["expected"])[:1000],str(item["steps"])[:2000]))
  return out or None
 except Exception as exc:
  app.logger.warning("LLM generation unavailable: %s",exc)
  return None

def browser_smoke_check(target_url):
 """Real browser navigation smoke check; does not claim to validate business rules."""
 from urllib.parse import urlparse
 parsed=urlparse(target_url)
 if parsed.scheme not in ("http","https") or not parsed.netloc:
  raise ValueError("Enter a valid http:// or https:// application URL.")
 try:
  from playwright.sync_api import sync_playwright
 except ImportError:
  raise RuntimeError("Playwright is not installed. Run: pip install playwright, then: playwright install chromium")
 with sync_playwright() as p:
  browser=p.chromium.launch(headless=True)
  page=browser.new_page()
  try:
   response=page.goto(target_url,wait_until="domcontentloaded",timeout=20000)
   return {"url":page.url,"title":page.title(),"http_status":response.status if response else None,
           "ok":bool(response and response.status < 400)}
  finally: browser.close()

def auth(f):
 @wraps(f)
 def w(*a,**k):
  if not session.get("uid"): return redirect(url_for("login"))
  return f(*a,**k)
 return w
def project_or_404(pid):
 p=conn().execute("SELECT * FROM projects WHERE id=? AND user_id=?",(pid,session["uid"])).fetchone()
 if not p: abort(404)
 return p
def generate(reqid,txt):
 # Requirement-driven heuristic generator. It creates reusable scenarios for
 # arbitrary requirement text; domain-specific adapters are needed for real execution.
 raw=txt.strip(); low=raw.lower(); out=[]
 words=re.findall(r"[a-zA-Z][a-zA-Z0-9_-]*",raw)
 subject=" ".join(words[:7]) if words else "requirement"
 def add(title,cat,data,expected,steps):
  out.append((reqid,title,cat,json.dumps(data),expected,steps))
 # Keep specific demo adapters for common flows so their examples can execute.
 known=any(k in low for k in ["login","log in","sign in","password","email","authenticate","register","registration","sign up","signup","create account","search","find","filter","payment","checkout","purchase","order","upload","file"])
 if any(x in low for x in ["login","log in","sign in","password","email","authenticate"]):
  for a in [("Login with valid credentials","Positive",{"email":"user@example.com","password":"Pass1234"},"Login successful","Enter valid demo credentials and submit."),("Login with incorrect password","Negative",{"email":"user@example.com","password":"Wrong123"},"Invalid email or password","Enter a valid email and incorrect password."),("Login with unregistered email","Negative",{"email":"unknown@example.com","password":"Pass1234"},"Invalid email or password","Use an email that is not registered."),("Login with empty email","Validation",{"email":"","password":"Pass1234"},"Email is required","Leave the email field empty."),("Login with empty password","Validation",{"email":"user@example.com","password":""},"Password is required","Leave the password field empty."),("Login with invalid email format","Validation",{"email":"bad-email","password":"Pass1234"},"Enter a valid email","Enter an incorrectly formatted email."),("Login with both fields empty","Validation",{"email":"","password":""},"Email and password are required","Submit both fields empty.")]: add(*a)
 if any(x in low for x in ["register","registration","sign up","signup","create account"]):
  for a in [("Register with valid details","Positive",{"name":"Demo","email":"new@example.com","password":"Pass1234"},"Registration successful","Enter valid registration details."),("Register with invalid email","Validation",{"name":"Demo","email":"bad-email","password":"Pass1234"},"Enter a valid email","Enter malformed email."),("Register with short password","Boundary",{"name":"Demo","email":"new@example.com","password":"123"},"Password must contain at least 8 characters","Enter a password below the minimum length."),("Register with empty name","Validation",{"name":"","email":"new@example.com","password":"Pass1234"},"Name is required","Leave the name empty.")]: add(*a)
 if any(x in low for x in ["search","find","filter"]):
  for a in [("Search with matching keyword","Positive",{"query":"test"},"Matching results displayed","Search for an existing keyword."),("Search with no matching keyword","Negative",{"query":"missing"},"No results found","Search for a keyword with no matches."),("Search with empty keyword","Validation",{"query":""},"Search keyword is required","Submit an empty search.")]: add(*a)
 if any(x in low for x in ["payment","checkout","purchase","order"]):
  for a in [("Payment with valid details","Positive",{"amount":100,"card":"valid"},"Payment successful","Submit valid demo payment details."),("Payment with declined details","Negative",{"amount":100,"card":"declined"},"Payment declined","Use a declined demo payment method."),("Payment with zero amount","Boundary",{"amount":0,"card":"valid"},"Amount must be greater than zero","Try a zero payment amount.")]: add(*a)
 if any(x in low for x in ["upload","file"]):
  for a in [("Upload supported file","Positive",{"filename":"sample.pdf"},"File uploaded","Upload a supported PDF file."),("Upload unsupported file","Negative",{"filename":"sample.exe"},"File type not supported","Upload an unsupported file type."),("Upload with empty filename","Validation",{"filename":""},"File is required","Submit without selecting a file.")]: add(*a)
 # Always add requirement-specific generic scenarios as well as any domain adapter cases.
 # These are test designs, not claims that an arbitrary target application can be executed.
 if not known:
  add(f"{subject}: verify normal/valid flow","Positive",{"scenario":"valid","requirement":raw},"Specified behaviour occurs for valid input",f"Provide valid data and verify the requirement: {raw}")
  add(f"{subject}: reject invalid input","Negative",{"scenario":"invalid","requirement":raw},"Invalid input is rejected with a clear message",f"Provide invalid data and verify safe rejection for: {raw}")
  add(f"{subject}: validate missing or empty data","Validation",{"scenario":"missing","requirement":raw},"Missing required data is handled correctly",f"Omit required data and verify validation for: {raw}")
  add(f"{subject}: verify boundary conditions","Boundary",{"scenario":"boundary","requirement":raw},"Minimum, maximum and boundary values are handled correctly",f"Check minimum, maximum and just-outside boundary values for: {raw}")
  add(f"{subject}: verify repeated submission","Reliability",{"scenario":"repeat","requirement":raw},"Repeated action does not create duplicate or inconsistent results",f"Repeat the action and verify consistent behaviour for: {raw}")
  add(f"{subject}: verify access and data safety","Security",{"scenario":"security","requirement":raw},"Unauthorised access and unsafe data are prevented",f"Check access control and data handling for: {raw}")
 # Infer CRUD and workflow expectations from plain-language requirements.
 if re.search(r"\b(add|create|register|submit|save|book|place)\b",low):
  add(f"{subject}: prevent duplicate creation","Negative",{"scenario":"duplicate-create","requirement":raw},"Duplicate records or actions are prevented or handled according to the specification", "Submit the same unique data or action twice and inspect the response and stored state.")
 if re.search(r"\b(update|edit|modify|change)\b",low):
  add(f"{subject}: update with valid and invalid values","Validation",{"scenario":"update-validation","requirement":raw},"Valid changes are saved and invalid changes are rejected without corrupting existing data", "Update one valid field, then try an invalid or missing value; verify persisted data.")
 if re.search(r"\b(delete|remove|cancel)\b",low):
  add(f"{subject}: verify delete/cancel confirmation and recovery","Negative",{"scenario":"delete-cancel","requirement":raw},"Only the intended record/action is removed and the result is clearly confirmed", "Attempt cancellation/removal, verify confirmation, target identity and resulting state.")
 if re.search(r"\b(role|admin|authori[sz]ed|permission|access|private|secure)\b",low):
  add(f"{subject}: verify role-based access","Security",{"scenario":"role-access","requirement":raw},"Only permitted users can perform the protected action", "Repeat the action as an authorised user and an unauthorised user; compare outcomes.")
 # Add cross-cutting scenarios for every requirement, including known domains.
 universal=[("Boundary value handling","Boundary",{"scenario":"minimum-maximum","requirement":raw},"Boundary values are handled according to the requirement","Test minimum, maximum and just-outside boundary values."),
 ("Repeated action consistency","Reliability",{"scenario":"repeat","requirement":raw},"Repeated actions produce consistent results","Repeat the same action and check for duplicate or inconsistent effects."),
 ("Unauthorised access protection","Security",{"scenario":"unauthorised","requirement":raw},"Unauthorised access is denied","Attempt the operation without the required permission."),
 ("Error message clarity","Usability",{"scenario":"error-message","requirement":raw},"A clear actionable error message is displayed","Trigger an invalid condition and inspect the message.")]
 existing={x[1].lower() for x in out}
 for a in universal:
  if a[0].lower() not in existing: add(*a)
 return out
def execute(row):
 d=json.loads(row["input_json"]); title=row["title"].lower()
 if "login" in title:
  email=d.get("email",""); pw=d.get("password","")
  actual=("Email is required" if not email else "Enter a valid email" if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$",email) else "Password is required" if not pw else "Login successful" if email=="user@example.com" and pw=="Pass1234" else "Invalid email or password")
 elif "register" in title:
  name=d.get("name",""); email=d.get("email",""); pw=d.get("password","")
  actual=("Name is required" if not name else "Enter a valid email" if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$",email) else "Password must contain at least 8 characters" if len(pw)<8 else "Registration successful")
 elif "search" in title:
  q=d.get("query",""); actual="Search keyword is required" if not q else "Matching results displayed" if q=="test" else "No results found"
 elif "payment" in title:
  actual="Amount must be greater than zero" if d.get("amount",0)<=0 else "Payment declined" if d.get("card")=="declined" else "Payment successful"
 elif "upload" in title:
  f=d.get("filename",""); actual="File is required" if not f else "File uploaded" if f.lower().endswith((".pdf",".png",".jpg",".jpeg")) else "File type not supported"
 else:
  actual="Manual verification required: connect this requirement to the target application or configure a test adapter."
  return actual,None
 return actual,actual==row["expected"]
def diagnose_result(row, actual, ok):
 title=(row["title"] or "").lower(); category=(row["category"] or "").lower()
 if ok is None:
  return {"diagnosis":"This scenario needs a connection to the target application. No real application behaviour was executed.","fix":"Configure an application adapter or mark this case for manual verification. Do not treat BLOCKED as PASS or FAIL.","alternatives":["Connect the relevant page/API and repeat with valid input.","Add a negative-input check for the same requirement.","Verify the stored result and user-visible message manually."]}
 if ok:
  return {"diagnosis":"The observed result matches the expected result for this configured demo check.","fix":"No correction indicated by this run. Keep this case in regression testing.","alternatives":["Repeat with boundary values.","Try missing and malformed input.","Check access permissions and repeated submissions where relevant."]}
 if "login" in title:
  diagnosis="Authentication response differs from the expected result. Check credential validation, account lookup, and field-level validation order."
  fix="Verify backend password checking and email validation; ensure invalid credentials never create an authenticated session."
  alts=["Try an unregistered email with a valid-format password.","Try an incorrect password for a known account.","Submit empty email and empty password separately.","Try malformed email and whitespace-only values."]
 elif "register" in title:
  diagnosis="Registration validation or account-creation behaviour differs from the expected result. Check required fields, uniqueness rules, and password policy."
  fix="Validate inputs on the server, enforce unique account identifiers, and save only after all validations pass."
  alts=["Register with an already-used email.","Try a password at the minimum allowed length and one character below it.","Submit each required field empty in turn.","Try leading/trailing whitespace and malformed email."]
 elif "payment" in title or "order" in title:
  diagnosis="Payment/order outcome differs from the expected result. Check amount validation, payment-provider response handling, and duplicate submission protection."
  fix="Reject non-positive amounts, verify provider status server-side, and use an idempotency key to avoid duplicate charges. Never store raw card details."
  alts=["Try zero and negative amounts.","Simulate a declined or timed-out payment.","Submit the same order twice and check for duplicate orders.","Verify order state after a failed payment."]
 elif "search" in title:
  diagnosis="Search behaviour differs from the expected result. Check query trimming, matching rules, case handling, and empty-result handling."
  fix="Normalize input consistently, validate empty queries, and return a clear empty-state response when there are no matches."
  alts=["Search with mixed-case text.","Search with leading/trailing spaces.","Search for a partial match and a no-match term.","Try punctuation and non-English characters if supported."]
 elif "upload" in title:
  diagnosis="File upload validation differs from the expected result. Check extension, content type, size limits, and server-side file inspection."
  fix="Validate file type and size on the server, generate safe filenames, and store uploads outside executable paths."
  alts=["Upload an allowed file at the maximum size.","Upload a disallowed extension.","Try an empty file and a file above the size limit.","Check that unauthorised users cannot upload."]
 else:
  diagnosis="The actual output does not match the expected behaviour. The requirement may be ambiguous, the test data may be unsuitable, or the application may contain a defect."
  fix="First confirm the expected result with the requirement owner. Then inspect input data, application logs, validation rules, and persisted state before changing code."
  alts=["Repeat with valid representative input.","Repeat with missing and invalid input.","Check minimum, maximum, and just-outside boundary values.","Verify permissions, repeated actions, and error-message clarity."]
 return {"diagnosis":diagnosis,"fix":fix,"alternatives":alts}
@app.route("/")
def home(): return redirect(url_for("dashboard") if session.get("uid") else url_for("login"))
@app.route("/register",methods=["GET","POST"])
def register():
 if request.method=="POST":
  name=request.form.get("name","").strip(); email=request.form.get("email","").strip().lower(); pw=request.form.get("password","")
  if not name or not email or not pw: flash("All fields are required.","danger")
  elif not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$",email): flash("Enter a valid email.","danger")
  elif len(pw)<8: flash("Password must contain at least 8 characters.","danger")
  else:
   try:
    with conn() as c: c.execute("INSERT INTO users(name,email,password_hash) VALUES(?,?,?)",(name,email,generate_password_hash(pw)))
    flash("Account created. Please login.","success"); return redirect(url_for("login"))
   except sqlite3.IntegrityError: flash("Email already registered.","danger")
 return render_template("register.html")
@app.route("/login",methods=["GET","POST"])
def login():
 if request.method=="POST":
  u=conn().execute("SELECT * FROM users WHERE email=?",(request.form.get("email","").strip().lower(),)).fetchone()
  if u and check_password_hash(u["password_hash"],request.form.get("password","")):
   session.clear(); session["uid"]=u["id"]; session["name"]=u["name"]; return redirect(url_for("dashboard"))
  flash("Invalid email or password.","danger")
 return render_template("login.html")
@app.route("/logout")
@auth
def logout(): session.clear(); return redirect(url_for("login"))
@app.route("/dashboard")
@auth
def dashboard():
 c=conn(); ps=c.execute("SELECT * FROM projects WHERE user_id=? ORDER BY id DESC",(session["uid"],)).fetchall()
 st=c.execute("""SELECT (SELECT COUNT(*) FROM projects WHERE user_id=?) projects,
 (SELECT COUNT(*) FROM cases x JOIN projects p ON p.id=x.project_id WHERE p.user_id=?) cases,
 (SELECT COALESCE(SUM(r.passed),0) FROM runs r JOIN projects p ON p.id=r.project_id WHERE p.user_id=?) passed,
 (SELECT COALESCE(SUM(r.failed),0) FROM runs r JOIN projects p ON p.id=r.project_id WHERE p.user_id=?) failed""",(session["uid"],)*4).fetchone()
 return render_template("dashboard.html",projects=ps,stats=st)
@app.route("/project/create",methods=["POST"])
@auth
def create_project():
 name=request.form.get("name","").strip()
 if name:
  with conn() as c:
   cur=c.execute("INSERT INTO projects(user_id,name,description) VALUES(?,?,?)",(session["uid"],name,request.form.get("description","")))
   starter=request.form.get("starter_requirement","").strip()
   if starter: c.execute("INSERT INTO requirements(project_id,text) VALUES(?,?)",(cur.lastrowid,starter))
 else: flash("Project name is required.","danger")
 return redirect(url_for("dashboard"))
@app.route("/project/<int:pid>")
@auth
def project(pid):
 p=project_or_404(pid); c=conn()
 reqs=c.execute("SELECT * FROM requirements WHERE project_id=?",(pid,)).fetchall()
 raw_cases=c.execute("SELECT * FROM cases WHERE project_id=? ORDER BY id",(pid,)).fetchall()
 cases=[]
 for item in raw_cases:
  row=dict(item)
  row["test_data"]=json.dumps(json.loads(row.get("input_json") or "{}"),ensure_ascii=False,indent=2)
  row["priority"]="High" if row["category"] in ["Security","Payment","Negative"] else "Medium" if row["category"] in ["Boundary","Validation","Reliability"] else "Low"
  cases.append(row)
 last=c.execute("SELECT * FROM runs WHERE project_id=? ORDER BY id DESC LIMIT 1",(pid,)).fetchone()
 return render_template("project.html",p=p,reqs=reqs,cases=cases,last=last,llm_configured=bool(os.environ.get("OPENAI_API_KEY","").strip()))
@app.route("/project/<int:pid>/requirement",methods=["POST"])
@auth
def add_req(pid):
 project_or_404(pid); txt=request.form.get("requirement","").strip()
 if txt:
  with conn() as c: c.execute("INSERT INTO requirements(project_id,text) VALUES(?,?)",(pid,txt))
 else: flash("Requirement is empty.","danger")
 return redirect(url_for("project",pid=pid))
@app.route("/project/<int:pid>/generate",methods=["POST"])
@auth
def generate_cases(pid):
 project_or_404(pid); c=conn(); reqs=c.execute("SELECT * FROM requirements WHERE project_id=?",(pid,)).fetchall()
 if not reqs: flash("Add a requirement first.","warning"); return redirect(url_for("project",pid=pid))
 with c:
  c.execute("DELETE FROM cases WHERE project_id=?",(pid,))
  llm_used=False
  for r in reqs:
   generated=llm_generate_requirement(r["id"],r["text"])
   if generated: llm_used=True
   else: generated=generate(r["id"],r["text"])
   for item in generated:
    c.execute("INSERT INTO cases(project_id,req_id,title,category,input_json,expected,steps) VALUES(?,?,?,?,?,?,?)",(pid,*item))
 flash("LLM-generated test cases created." if llm_used else "Test cases generated using built-in rule-based mode. Add OPENAI_API_KEY to enable LLM generation.","success")
 return redirect(url_for("project",pid=pid))
@app.route("/project/<int:pid>/execute",methods=["POST"])
@auth
def execute_cases(pid):
 project_or_404(pid); c=conn(); cases=c.execute("SELECT * FROM cases WHERE project_id=? ORDER BY id",(pid,)).fetchall()
 if not cases: flash("Generate test cases first.","warning"); return redirect(url_for("project",pid=pid))
 results=[]
 for x in cases:
  actual,ok=execute(x); status="BLOCKED" if ok is None else "PASS" if ok else "FAIL"
  insight=diagnose_result(x,actual,ok)
  results.append({"id":x["id"],"title":x["title"],"category":x["category"],"expected":x["expected"],"actual":actual,"status":status,"req_id":x["req_id"],"reason":insight["diagnosis"],"diagnosis":insight["diagnosis"],"fix":insight["fix"],"alternatives":insight["alternatives"]})
 seen=set(); dup=0
 for x in cases:
  key=(re.sub(r"[^a-z0-9]+"," ",x["title"].lower()).strip(),x["input_json"])
  if key in seen: dup+=1
  seen.add(key)
 totalreq=c.execute("SELECT COUNT(*) FROM requirements WHERE project_id=?",(pid,)).fetchone()[0]
 covered=len({x["req_id"] for x in results if x["req_id"]})
 coverage=round(covered*100/totalreq,2) if totalreq else 0
 passed=sum(x["status"]=="PASS" for x in results); failed=sum(x["status"]=="FAIL" for x in results)
 with c:
  cur=c.execute("INSERT INTO runs(project_id,total,passed,failed,duplicates,coverage,created,results) VALUES(?,?,?,?,?,?,?,?)",(pid,len(results),passed,failed,dup,coverage,datetime.now().isoformat(timespec="seconds"),json.dumps(results)))
 return redirect(url_for("run_report",pid=pid,rid=cur.lastrowid))
@app.route("/project/<int:pid>/browser-check",methods=["POST"])
@auth
def browser_check(pid):
 project_or_404(pid)
 target=request.form.get("target_url","").strip()
 try:
  result=browser_smoke_check(target)
  if result["ok"]:
   flash(f"Browser smoke check PASSED · HTTP {result['http_status']} · {result['title'] or 'No page title'}","success")
  else:
   flash(f"Browser smoke check FAILED · HTTP {result['http_status']} · {result['url']}","danger")
 except Exception as exc:
  flash(str(exc),"warning")
 return redirect(url_for("project",pid=pid))

@app.route("/project/<int:pid>/run/<int:rid>")
@auth
def run_report(pid,rid):
 p=project_or_404(pid); c=conn(); run=c.execute("SELECT * FROM runs WHERE id=? AND project_id=?",(rid,pid)).fetchone()
 if not run: abort(404)
 results=json.loads(run["results"]); reqs=c.execute("SELECT * FROM requirements WHERE project_id=?",(pid,)).fetchall()
 covered={x["req_id"] for x in results}; missing=[r for r in reqs if r["id"] not in covered]
 seen=set(); duplicates=[]
 for x in results:
  key=re.sub(r"[^a-z0-9]+"," ",x["title"].lower()).strip()
  if key in seen: duplicates.append(x["title"])
  seen.add(key)
 return render_template("run.html",p=p,run=run,results=results,missing=missing,duplicates=duplicates)
@app.route("/project/<int:pid>/report/<int:rid>.csv")
@auth
def csv_report(pid,rid):
 project_or_404(pid); r=conn().execute("SELECT * FROM runs WHERE id=? AND project_id=?",(rid,pid)).fetchone()
 if not r: abort(404)
 s=io.StringIO(); w=csv.writer(s); w.writerow(["ID","Test case","Category","Expected","Actual","Status","Analysis"])
 for x in json.loads(r["results"]): w.writerow([x["id"],x["title"],x["category"],x["expected"],x["actual"],x["status"],x.get("reason","")])
 return send_file(io.BytesIO(s.getvalue().encode("utf-8-sig")),mimetype="text/csv",as_attachment=True,download_name=f"test_report_{rid}.csv")
@app.route("/project/<int:pid>/report/<int:rid>.pdf")
@auth
def pdf_report(pid,rid):
 project_or_404(pid); r=conn().execute("SELECT * FROM runs WHERE id=? AND project_id=?",(rid,pid)).fetchone()
 if not r: abort(404)
 try:
  from reportlab.lib.pagesizes import A4
  from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle
  from reportlab.lib import colors
  from reportlab.lib.styles import getSampleStyleSheet
 except ImportError:
  flash("PDF package missing. Run pip install reportlab.","danger"); return redirect(url_for("run_report",pid=pid,rid=rid))
 b=io.BytesIO(); doc=SimpleDocTemplate(b,pagesize=A4); sty=getSampleStyleSheet()
 story=[Paragraph("Software Test Execution Report",sty["Title"]),Paragraph("Project: "+project_or_404(pid)["name"],sty["Heading2"]),Paragraph(f"Total {r['total']} | Passed {r['passed']} | Failed {r['failed']} | Duplicates {r['duplicates']} | Requirement coverage {r['coverage']}%",sty["Normal"]),Spacer(1,12)]
 rows=[["ID","Test case","Expected","Actual","Status"]]
 for x in json.loads(r["results"]): rows.append([str(x["id"]),x["title"],x["expected"],x["actual"],x["status"]])
 t=Table(rows,repeatRows=1,colWidths=[28,145,110,110,50]); t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#243b53")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),.4,colors.grey),("FONTSIZE",(0,0),(-1,-1),7),("VALIGN",(0,0),(-1,-1),"TOP")]))
 story.append(t); doc.build(story); b.seek(0)
 return send_file(b,mimetype="application/pdf",as_attachment=True,download_name=f"test_report_{rid}.pdf")

@app.route("/project/<int:pid>/case/<int:cid>/edit",methods=["POST"])
@auth
def edit_case(pid,cid):
 project_or_404(pid); title=request.form.get("title","").strip(); expected=request.form.get("expected","").strip(); steps=request.form.get("steps","").strip()
 with conn() as c:
  old=c.execute("SELECT * FROM cases WHERE id=? AND project_id=?",(cid,pid)).fetchone()
  if not old: abort(404)
  version=c.execute("SELECT COALESCE(MAX(version),0)+1 FROM case_versions WHERE case_id=?",(cid,)).fetchone()[0]
  c.execute("INSERT INTO case_versions(case_id,project_id,title,expected,steps,version,changed) VALUES(?,?,?,?,?,?,?)",(cid,pid,old["title"],old["expected"],old["steps"],version,datetime.now().isoformat(timespec="seconds")))
  cur=c.execute("UPDATE cases SET title=?,expected=?,steps=? WHERE id=? AND project_id=?",(title,expected,steps,cid,pid))
 if not cur.rowcount: abort(404)
 flash("Test case updated.","success"); return redirect(url_for("project",pid=pid))
@app.route("/project/<int:pid>/case/<int:cid>/delete",methods=["POST"])
@auth
def delete_case(pid,cid):
 project_or_404(pid)
 with conn() as c: c.execute("DELETE FROM cases WHERE id=? AND project_id=?",(cid,pid))
 flash("Test case deleted.","success"); return redirect(url_for("project",pid=pid))
@app.route("/project/<int:pid>/ideas")
@auth
def requirement_ideas(pid):
 p=project_or_404(pid)
 ideas=[("User authentication","As a registered user, I should be able to sign in with valid credentials and receive a clear error for invalid credentials."),("Student management","An administrator should be able to add, view, update, search and delete student records with required-field validation."),("Online payment","A customer should be able to complete an order payment, while invalid, declined and zero-amount transactions are rejected."),("File upload","A user should be able to upload supported file types within the size limit and receive validation for unsupported files."),("Search and filter","A user should be able to search records by keyword and filter results by selected criteria."),("Role-based access","Only authorised roles should be able to access protected pages and perform restricted actions.")]
 return render_template("ideas.html",p=p,ideas=ideas)


@app.route("/project/<int:pid>/intelligence")
@auth
def intelligence(pid):
 p=project_or_404(pid); c=conn()
 reqs=c.execute("SELECT * FROM requirements WHERE project_id=?",(pid,)).fetchall()
 cases=c.execute("SELECT * FROM cases WHERE project_id=? ORDER BY id",(pid,)).fetchall()
 rows=[]
 for r in reqs:
  linked=[x for x in cases if x["req_id"]==r["id"]]
  risk="High" if re.search(r"payment|password|security|delete|personal|admin|permission|medical|bank",r["text"],re.I) else "Medium" if re.search(r"login|register|update|upload|validation",r["text"],re.I) else "Low"
  rows.append({"req":r,"count":len(linked),"risk":risk})
 quality=[]
 for x in cases:
  score=sum(bool(x[k]) for k in ["title","expected","steps"])*25 + (25 if x["input_json"] and x["input_json"]!="{}" else 0)
  quality.append({"case":x,"score":score,"risk":"High" if x["category"] in ["Security","Payment"] else "Medium" if x["category"] in ["Negative","Boundary","Validation"] else "Low"})
 history=c.execute("SELECT * FROM runs WHERE project_id=? ORDER BY id DESC",(pid,)).fetchall()
 versions=c.execute("SELECT * FROM case_versions WHERE project_id=? ORDER BY id DESC LIMIT 30",(pid,)).fetchall()
 return render_template("intelligence.html",p=p,rows=rows,quality=quality,history=history,versions=versions)

@app.route("/project/<int:pid>/upload",methods=["POST"])
@auth
def upload_requirements(pid):
 project_or_404(pid); f=request.files.get("file")
 if not f or not f.filename: flash("Choose a TXT or CSV file first.","warning"); return redirect(url_for("project",pid=pid))
 name=f.filename.lower()
 if not name.endswith((".txt",".csv")): flash("Only TXT and CSV files are supported.","danger"); return redirect(url_for("project",pid=pid))
 content=f.read().decode("utf-8-sig",errors="replace")
 items=[]
 if name.endswith(".csv"):
  for row in csv.reader(io.StringIO(content)):
   if row and any(x.strip() for x in row): items.append(" ".join(x.strip() for x in row if x.strip()))
 else: items=[x.strip(" -*	") for x in content.splitlines() if x.strip()]
 with conn() as c:
  for item in items[:500]: c.execute("INSERT INTO requirements(project_id,text) VALUES(?,?)",(pid,item))
 flash(f"Imported {min(len(items),500)} requirement(s). Review them and generate test cases.","success")
 return redirect(url_for("project",pid=pid))

@app.route("/project/<int:pid>/traceability.csv")
@auth
def traceability_csv(pid):
 project_or_404(pid); c=conn(); reqs=c.execute("SELECT * FROM requirements WHERE project_id=?",(pid,)).fetchall(); cases=c.execute("SELECT * FROM cases WHERE project_id=?",(pid,)).fetchall()
 out=io.StringIO(); w=csv.writer(out); w.writerow(["Requirement ID","Requirement","Test Case ID","Test Case","Category","Expected Result"])
 for r in reqs:
  linked=[x for x in cases if x["req_id"]==r["id"]]
  if linked:
   for x in linked: w.writerow([r["id"],r["text"],x["id"],x["title"],x["category"],x["expected"]])
  else: w.writerow([r["id"],r["text"],"","NOT COVERED","",""])
 return send_file(io.BytesIO(out.getvalue().encode("utf-8-sig")),mimetype="text/csv",as_attachment=True,download_name=f"traceability_project_{pid}.csv")

@app.route("/project-starters")
@auth
def project_starters():
 starters=[
  ("Student Management System","Manage student registration, profiles, attendance, marks, courses, search and reports.","An administrator can create, view, update, search and delete student records. Email or register number must be unique. Marks must be between 0 and 100. Attendance must be recorded per student and date."),
  ("Online Food Ordering System","Browse restaurants, search food, manage cart, apply coupons, place orders and track delivery.","A customer can browse food items, add and remove cart items, change quantities, apply valid coupons, place an order with a delivery address, choose a payment method and track order status. Invalid coupons and non-positive quantities must be rejected."),
  ("Library Management System","Manage books, members, borrowing, returns, reservations, and overdue fines.","A librarian can add, search, update and remove books. Members can borrow available books, return borrowed books, reserve unavailable books and view due dates. The system must prevent borrowing beyond the allowed limit and calculate overdue fines."),
  ("Hospital Appointment System","Manage patient registration, doctor schedules, appointments, cancellations and visit records.","A patient can register, search doctors by specialty, view available appointment slots, book and cancel appointments. The system must prevent double booking and validate required patient details."),
  ("E-Commerce Shopping System","Manage product catalogue, cart, checkout, payments, orders, returns and reviews.","A customer can browse and search products, filter by category, add items to cart, update quantities, checkout with a valid address, pay, track orders and request returns within the allowed period. Stock must not become negative."),
  ("Employee Leave Management System","Manage employee profiles, leave requests, approvals, balances and reports.","An employee can submit a leave request with dates and reason, view leave balance and cancel pending requests. A manager can approve or reject requests. The system must prevent overlapping leave requests and reject invalid date ranges.")]
 return render_template("starters.html",starters=starters)

@app.errorhandler(404)
def missing(e): return render_template("error.html"),404
init()
if __name__=="__main__": app.run(host="127.0.0.1",port=int(os.environ.get("PORT",5000)),debug=False)
