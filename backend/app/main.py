"""FastAPI entrypoint.

Run from the `backend/` folder:
    uvicorn app.main:app --reload --port 8000

Routers for each stage are added here as they are built.
"""
from __future__ import annotations

import logging
import hashlib
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, UploadFile, File, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import select
from pydantic import BaseModel, Field, field_validator
from pathlib import Path
import re, smtplib, ssl, json, csv, io
from email.message import EmailMessage
from datetime import date

from .config import get_settings, looks_like_email
from .db import init_db, get_db
from .models import *

log = logging.getLogger("coldmail")
logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(name)s  %(message)s")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    init_db()
    seed_database()
    for warning in settings.warnings:
        log.warning(warning)
    if settings.test_mode:
        log.info("TEST_MODE is ON: every email would go to %s", settings.test_recipient or "(TEST_RECIPIENT not set)")
    else:
        log.warning("TEST_MODE is OFF: sending is disabled in this build.")
    yield


app = FastAPI(title="Cold Email Tool (India startups)", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def protect_api(request, call_next):
    """Require a per-browser workspace capability for private or mutating routes."""
    public = request.url.path in {"/api/health", "/api/config", "/"} or (
        request.method == "GET" and re.fullmatch(r"/api/people/\d+(?:/email-candidates)?", request.url.path)
    )
    if request.url.path.startswith("/api/") and not public:
        workspace_key = request.headers.get("x-workspace-id", "")
        if len(workspace_key) < 32 or len(workspace_key) > 128:
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "This browser workspace is missing or invalid. Refresh the page to create one."}, status_code=401)
    return await call_next(request)


def workspace_id(x_workspace_id: str | None = Header(None, alias="X-Workspace-ID")) -> str:
    if not x_workspace_id or len(x_workspace_id) < 32 or len(x_workspace_id) > 128:
        raise HTTPException(401, "Invalid browser workspace")
    return hashlib.sha256(x_workspace_id.encode("utf-8")).hexdigest()


class ProfileIn(BaseModel):
    full_name: str = Field(default="", max_length=200)
    headline: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=120)
    summary: str = Field(default="", max_length=5000)
    target_roles: list[str] = Field(default_factory=list, max_length=30)
    skills: list[str] = Field(default_factory=list, max_length=100)
    interests: list[str] = Field(default_factory=list, max_length=100)
    education: list[dict] = Field(default_factory=list, max_length=30)
    experience: list[dict] = Field(default_factory=list, max_length=30)
    confirmed: bool = False

    @field_validator("target_roles", "skills", "interests")
    @classmethod
    def clean_string_lists(cls, values):
        out=[]; seen=set()
        for value in values:
            value=str(value).strip()[:120]
            key=value.casefold()
            if value and key not in seen:
                out.append(value); seen.add(key)
        return out

class DraftIn(BaseModel):
    person_id: int
    subject: str = ""
    body: str = ""

class SendIn(BaseModel):
    draft_id: int
    recipient: str = ""

class OutreachIn(BaseModel):
    person_id: int
    status: str = "Draft"
    notes: str = Field(default="", max_length=5000)
    follow_up_date: date | None = None


def seed_database():
    """Load sourced sample rows from the versioned seed CSV, idempotently."""
    from .db import get_engine
    p = Path(__file__).resolve().parent / "seed" / "startups.csv"
    with get_engine().connect() as conn:
        from sqlalchemy.orm import Session
        with Session(bind=conn) as db:
            with p.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    company = db.scalar(select(Company).where(Company.name == row["company"]))
                    if not company:
                        company = Company(name=row["company"], sector=row["sector"], stage=row["stage"], city=row["city"], website=row["website"], domain=row["domain"], description=row["description"], source_url=row["company_source"], data_status="verified")
                        db.add(company); db.flush()
                    if row["founder"] and not db.scalar(select(Person.id).where(Person.company_id==company.id,Person.full_name==row["founder"])):
                        db.add(Person(company_id=company.id, full_name=row["founder"], role=row["role"], person_type="founder", bio=row["bio"], website_url=row["website"], source_url=row["person_source"], data_status="verified", notes="Public professional information only. Email candidates are tracked separately with source and verification state."))
            email_file=Path(__file__).resolve().parents[2] / "data" / "founder_email_sample.csv"
            with email_file.open(encoding="utf-8-sig",newline="") as f:
                for row in csv.DictReader(f):
                    if not row.get("email_candidate"):
                        continue
                    person=db.scalar(select(Person).join(Company).where(Person.full_name==row["founder"],Company.name==row["company"]))
                    if person and not db.scalar(select(PersonEmail.id).where(PersonEmail.person_id==person.id,PersonEmail.address==row["email_candidate"])):
                        origin="found" if row["result"]=="found" else "guessed"
                        confidence=75 if origin=="found" else 20
                        db.add(PersonEmail(person_id=person.id,address=row["email_candidate"],origin=origin,origin_source=row["source"],verification="unverified",confidence=confidence,checks={"finding_note":row["notes"]}))
            db.commit()


def profile_dict(db: Session, workspace: str):
    p = db.execute(select(UserProfile).options(joinedload(UserProfile.education), joinedload(UserProfile.experience), joinedload(UserProfile.skills), joinedload(UserProfile.interests)).where(UserProfile.workspace_id == workspace)).unique().scalar_one_or_none()
    if not p: return None
    return {"id":p.id,"full_name":p.full_name,"headline":p.headline,"location":p.location,"summary":p.summary,"target_roles":p.target_roles,"confirmed":p.confirmed,"cv_filename":p.cv_filename,"extraction_method":p.extraction_method,"education":[{"institution":x.institution,"degree":x.degree,"field":x.field} for x in p.education],"experience":[{"company":x.company,"title":x.title,"description":x.description} for x in p.experience],"skills":[x.skill for x in p.skills],"interests":[x.interest for x in p.interests]}


def save_profile(db: Session, data: dict, workspace: str):
    p = db.scalar(select(UserProfile).where(UserProfile.workspace_id == workspace))
    if not p: p=UserProfile(workspace_id=workspace); db.add(p)
    for k in ("full_name","headline","location","summary","target_roles","confirmed"):
        if k in data: setattr(p,k,data[k])
    for rel, model, key in (("education",UserEducation,"institution"),("experience",UserExperience,"company"),("skills",UserSkill,"skill"),("interests",UserInterest,"interest")):
        if rel in data:
            getattr(p,rel).clear()
            for row in data[rel]:
                if isinstance(row,str): row={key:row}
                if row.get(key): getattr(p,rel).append(model(**{k:v for k,v in row.items() if k in model.__table__.columns.keys() and k not in ("id","profile_id")}))
    db.commit(); return profile_dict(db, workspace)


@app.get("/")
def home():
    return {"service": "Reach API", "health": "/api/health"}

@app.get("/api/profile")
def get_profile(db:Session=Depends(get_db), workspace:str=Depends(workspace_id)): return profile_dict(db,workspace)

@app.put("/api/profile")
def put_profile(data:ProfileIn, db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    if data.confirmed and not data.full_name.strip():
        raise HTTPException(400,"Add your name before confirming this profile")
    return save_profile(db,data.model_dump(),workspace)

@app.post("/api/profile/upload")
async def upload_cv(file:UploadFile=File(...), db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    name=(file.filename or "").lower()
    raw=await file.read(8_000_001)
    if len(raw)>8_000_000: raise HTTPException(413,"CV must be smaller than 8 MB")
    try:
        if name.endswith(".pdf"):
            import pdfplumber
            with pdfplumber.open(io.BytesIO(raw)) as pdf: text="\n".join(p.extract_text() or "" for p in pdf.pages[:40])[:50000]
        elif name.endswith(".docx"):
            from docx import Document
            text="\n".join(p.text for p in Document(io.BytesIO(raw)).paragraphs)
        else: raise HTTPException(415,"Upload a PDF or DOCX file")
    except HTTPException: raise
    except Exception: raise HTTPException(400,"Could not read this file. Check that it is a valid, text-based PDF or DOCX.")
    if not text.strip(): raise HTTPException(400,"No selectable text found. Try a text-based CV or fill the profile manually.")
    found_skills=[s for s in ["Python","JavaScript","TypeScript","React","FastAPI","Django","SQL","PostgreSQL","Machine Learning","Product Management","Sales","Marketing","Figma","Java","Go","AWS"] if re.search(r"\b"+re.escape(s)+r"\b",text,re.I)]
    name_match=re.search(r"(?m)^([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\s*$",text)
    p=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    if not p: p=UserProfile(workspace_id=workspace); db.add(p)
    p.cv_filename=file.filename or "cv"; p.cv_text=text[:50000]; p.extraction_method="rules"; p.confirmed=False
    if name_match and not p.full_name: p.full_name=name_match.group(1)
    db.commit()
    data=profile_dict(db,workspace) or {}
    if found_skills: data["skills"]=found_skills
    data["extracted_preview"]=text[:1200]
    return data

@app.get("/api/people")
def people(db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    rows=db.scalars(select(Person).options(joinedload(Person.company),joinedload(Person.experience),joinedload(Person.education))).unique().all()
    p=profile_dict(db,workspace) or {}; user_skills={x.lower() for x in p.get("skills",[])}; interests={x.lower() for x in p.get("interests",[])}
    out=[]
    for person in rows:
        company=person.company; signals=[]; score=0
        for skill in user_skills:
            if skill in (company.description+" "+company.sector).lower(): score+=12; signals.append({"name":"Skill relevance","points":12,"evidence":skill})
        for interest in interests:
            if interest in (company.description+" "+company.sector).lower(): score+=15; signals.append({"name":"Interest match","points":15,"evidence":interest})
        for skill in user_skills:
            if any(skill in exp.title.lower() for exp in person.experience): score+=8; signals.append({"name":"Role overlap","points":8,"evidence":skill}); break
        if p.get("location") and p["location"].lower() in company.city.lower(): score+=8; signals.append({"name":"Location","points":8,"evidence":company.city})
        if not signals: signals=[{"name":"Startup pool fit","points":5,"evidence":company.sector}]; score=5
        out.append({"id":person.id,"full_name":person.full_name,"role":person.role,"type":person.person_type,"company":company.name,"company_id":company.id,"sector":company.sector,"city":company.city,"description":company.description,"score":min(100,score),"signals":signals,"reason":signals[0]["evidence"]+" is a direct match for this profile.","data_status":person.data_status,"source_url":person.source_url})
    return sorted(out,key=lambda x:x["score"],reverse=True)

@app.get("/api/people/{person_id}")
def person_detail(person_id:int,db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    p=db.scalar(select(Person).options(joinedload(Person.company),joinedload(Person.experience),joinedload(Person.education),joinedload(Person.emails)).where(Person.id==person_id))
    if not p: raise HTTPException(404,"Person not found")
    data={"id":p.id,"full_name":p.full_name,"role":p.role,"bio":p.bio,"company":p.company.name,"sector":p.company.sector,"city":p.company.city,"website":p.company.website,"company_description":p.company.description,"source_url":p.source_url,"data_status":p.data_status,"experience":[{"company":x.company,"title":x.title,"source_url":x.source_url} for x in p.experience],"education":[{"institution":x.institution,"degree":x.degree,"source_url":x.source_url} for x in p.education],"emails":[{"id":x.id,"address":x.address,"origin":x.origin,"verification":x.verification,"confidence":x.confidence,"source":x.origin_source} for x in p.emails]}
    return data

@app.post("/api/drafts")
def make_draft(data:DraftIn,db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    profile=profile_dict(db,workspace); person=db.scalar(select(Person).options(joinedload(Person.company)).where(Person.id==data.person_id))
    if not profile or not profile.get("confirmed"): raise HTTPException(400,"Add and confirm your background first")
    if not person: raise HTTPException(404,"Person not found")
    p=profile
    shared=[s for s in p["skills"] if s.lower() in (person.company.description+" "+person.company.sector).lower()]
    role=', '.join(p['target_roles']) if p['target_roles'] else 'relevant roles'
    if shared:
        fact=shared[0]
        opener=f"My background includes {fact}, which connects to {person.company.name}’s work."
        facts=[fact]
    else:
        opener=f"I’m exploring {role} opportunities and would like to learn more about your work at {person.company.name}."
        facts=[]
    body=f"Hi {person.full_name.split()[0]},\n\nI’m {p['full_name'] or 'a job seeker'}. {opener} Would you be open to a brief conversation about where my experience could be useful?\n\nBest,\n{p['full_name'] or '[Your name]'}\n\nIf this is not relevant, please let me know and I won’t follow up."
    profile_row=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    draft=Draft(profile_id=profile_row.id,person_id=person.id,subject=f"Exploring opportunities at {person.company.name}",body=body,facts_used=facts,generation_method="template")
    db.add(draft); db.commit(); db.refresh(draft)
    o=db.scalar(select(Outreach).where(Outreach.profile_id==profile_row.id,Outreach.person_id==person.id))
    if not o: db.add(Outreach(profile_id=profile_row.id,person_id=person.id,draft_id=draft.id,status="Draft"))
    db.commit(); return {"id":draft.id,"person_id":draft.person_id,"subject":draft.subject,"body":draft.body,"facts_used":draft.facts_used,"generation_method":draft.generation_method}

@app.put("/api/drafts/{draft_id}")
def update_draft(draft_id:int,data:dict,db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    draft=db.scalar(select(Draft).join(UserProfile).where(Draft.id==draft_id,UserProfile.workspace_id==workspace))
    if not draft: raise HTTPException(404,"Draft not found")
    draft.subject=str(data.get("subject",draft.subject))[:300]
    draft.body=str(data.get("body",draft.body))[:10000]
    draft.edited=True
    db.commit()
    return {"id":draft.id,"subject":draft.subject,"body":draft.body,"facts_used":draft.facts_used,"edited":draft.edited}

@app.get("/api/drafts")
def list_drafts(db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    profile_row=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    if not profile_row: return []
    rows=db.execute(select(Draft,Person,Company).join(Person,Person.id==Draft.person_id)
        .join(Company,Company.id==Person.company_id).where(Draft.profile_id==profile_row.id)
        .order_by(Draft.updated_at.desc())).all()
    return [{"id":d.id,"person_id":d.person_id,"person":person.full_name,
             "company":company.name,"subject":d.subject,"body":d.body,
             "facts_used":d.facts_used,"generation_method":d.generation_method,
             "edited":d.edited,"updated_at":d.updated_at.isoformat()} for d,person,company in rows]

@app.post("/api/drafts/{draft_id}/send")
def send_draft(draft_id:int,data:SendIn,db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    cfg=get_settings(); draft=db.scalar(select(Draft).join(UserProfile).where(Draft.id==draft_id,UserProfile.workspace_id==workspace)); actual=cfg.test_recipient if cfg.test_mode else ""
    outcome="blocked"; error=""
    if data.draft_id!=draft_id: error="Draft ID does not match this request."
    elif not cfg.test_mode: error="TEST_MODE is off; sending is disabled in this build."
    elif not looks_like_email(actual): error="Set a valid TEST_RECIPIENT in .env."
    elif not cfg.smtp_configured: error="SMTP_USERNAME and SMTP_APP_PASSWORD are required for test sends."
    elif not draft: error="Draft not found."
    else:
        try:
            msg=EmailMessage(); msg["Subject"]=draft.subject; msg["From"]=cfg.smtp_username; msg["To"]=actual; msg.set_content(draft.body)
            with smtplib.SMTP(cfg.smtp_host,cfg.smtp_port,timeout=20) as smtp:
                smtp.starttls(context=ssl.create_default_context()); smtp.login(cfg.smtp_username,cfg.smtp_app_password); smtp.send_message(msg)
            outcome="sent"
        except Exception as e: outcome="failed"; error=str(e)
    db.add(SendLog(draft_id=draft.id if draft else None,intended_recipient=(data.recipient or "")[:320],actual_recipient=actual,outcome=outcome,error=error[:1000],test_mode=cfg.test_mode)); db.commit()
    if outcome!="sent": raise HTTPException(400,error)
    o=db.scalar(select(Outreach).where(Outreach.profile_id==draft.profile_id,Outreach.person_id==draft.person_id))
    if o: o.status="Sent"; o.last_contacted_at=utcnow(); db.commit()
    return {"sent":True,"to":actual,"test_mode":True}

@app.get("/api/outreach")
def outreach_list(db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    profile_row=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    if not profile_row: return []
    rows=db.execute(select(Outreach).options(joinedload(Outreach.history)).where(Outreach.profile_id==profile_row.id)).unique().scalars().all()
    return [{"id":o.id,"person_id":o.person_id,"person":db.get(Person,o.person_id).full_name,"company":db.get(Person, o.person_id).company.name,"status":o.status,"notes":o.notes,"follow_up_date":str(o.follow_up_date) if o.follow_up_date else "","history":[{"from":h.from_status,"to":h.to_status,"note":h.note,"at":h.changed_at.isoformat()} for h in o.history]} for o in rows]

@app.post("/api/outreach")
def create_outreach(data:OutreachIn,db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    if data.status not in OUTREACH_STATUSES: raise HTTPException(400,"Unknown status")
    profile_row=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    if not profile_row: raise HTTPException(400,"Add your profile before tracking outreach")
    if not db.get(Person,data.person_id): raise HTTPException(404,"Person not found")
    o=db.scalar(select(Outreach).where(Outreach.profile_id==profile_row.id,Outreach.person_id==data.person_id))
    if not o:
        o=Outreach(profile_id=profile_row.id,person_id=data.person_id,status="Draft")
        db.add(o)
    old=o.status or "Draft"; o.status=data.status;o.notes=data.notes;o.follow_up_date=data.follow_up_date
    if old!=o.status: o.history.append(OutreachHistory(from_status=old,to_status=o.status,note=data.notes))
    db.commit(); return {"id":o.id,"status":o.status}

@app.post("/api/email-check")
def check_email(data:dict,db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    address=str(data.get("email","")).strip()[:320]; syntax=looks_like_email(address); domain=address.rsplit("@",1)[-1] if "@" in address else ""
    mx=[]; mx_ok=False; mx_status="not_checked"
    if syntax:
        mx_status="unavailable"
        try:
            import dns.resolver
            mx=[str(x.exchange).rstrip(".") for x in dns.resolver.resolve(domain,"MX",lifetime=3)]; mx_ok=bool(mx); mx_status="found" if mx_ok else "no_mx"
        except Exception as exc:
            if exc.__class__.__name__ in {"NXDOMAIN","NoAnswer"}:
                mx_status="no_mx"
    confidence=(35 if syntax else 0)+(35 if mx_ok else 0)
    status="invalid" if not syntax else "unknown" if mx_status=="unavailable" else "unknown" if mx_ok else "risky"
    email_row=None
    if data.get("email_id"):
        email_row=db.scalar(select(PersonEmail).join(Person).where(PersonEmail.id==int(data["email_id"]),Person.id==data.get("person_id")))
    if not email_row and data.get("person_id") and looks_like_email(address):
        person=db.get(Person,int(data["person_id"]))
        if person:
            email_row=db.scalar(select(PersonEmail).where(PersonEmail.person_id==person.id,PersonEmail.address==address))
            if not email_row:
                email_row=PersonEmail(person_id=person.id,address=address,origin="guessed",origin_source=str(data.get("source") or "User checked generated pattern"),verification="unverified",confidence=int(data.get("source_confidence") or 0))
                db.add(email_row)
    if email_row:
        email_row.verification=status if status in EMAIL_VERIFICATIONS else "unknown"
        email_row.confidence=confidence
        email_row.checks={"syntax_valid":syntax,"mx_status":mx_status,"mx_hosts":mx,"smtp_checked":False}
        email_row.checked_at=utcnow()
        db.commit()
    return {"email":address,"syntax":{"valid":syntax},"mx":{"status":mx_status,"has_mx":mx_ok,"hosts":mx},"smtp":{"checked":False,"result":"Not probed: SMTP mailbox probes are unreliable and can trigger provider defenses."},"status":status,"confidence":confidence,"limits":"MX confirms a receiving domain, not a mailbox. DNS can be unavailable from this runtime. Catch-all, greylisting, and blocked SMTP probes prevent reliable inbox confirmation."}

@app.get("/api/people/{person_id}/email-candidates")
def email_candidates(person_id:int,db:Session=Depends(get_db), workspace:str=Depends(workspace_id)):
    person=db.get(Person,person_id)
    if not person: raise HTTPException(404,"Person not found")
    # Candidate patterns are deliberately unverified; never auto-send them.
    tokens=[re.sub(r"[^a-z]","",x.lower()) for x in person.full_name.split()]
    tokens=[x for x in tokens if x]
    if not tokens: return {"person":person.full_name,"domain":person.company.domain,"candidates":[]}
    first,last=tokens[0],tokens[-1]; domain=person.company.domain
    patterns=[(first+"@"+domain,"first@domain",25),(first+"."+last+"@"+domain,"first.last@domain",20),(first[0]+last+"@"+domain,"f.last@domain",15)]
    known=[{"id":x.id,"email":x.address,"origin":x.origin,"status":"found on cited public source; mailbox unverified" if x.origin=="found" else x.verification+" / checked" if x.checked_at else "guessed / unverified","pattern":"public source" if x.origin=="found" else "pattern guess","confidence":x.confidence,"source":x.origin_source} for x in person.emails]
    seen={x["email"].lower() for x in known}
    guesses=[{"email":address,"origin":"guessed","status":"guessed / unverified","pattern":pattern,"confidence":score,"source":"Generated from public name + company website domain; not found on a public page. Do not treat as a real address."} for address,pattern,score in patterns if address.lower() not in seen]
    return {"person":person.full_name,"domain":domain,"candidates":known+guesses}

@app.get("/api/send-log")
def send_log(db:Session=Depends(get_db),workspace:str=Depends(workspace_id)):
    profile_row=db.scalar(select(UserProfile).where(UserProfile.workspace_id==workspace))
    if not profile_row: return []
    draft_ids=select(Draft.id).where(Draft.profile_id==profile_row.id)
    return [{"id":x.id,"intended":x.intended_recipient,"actual":x.actual_recipient,"outcome":x.outcome,"error":x.error,"at":x.created_at.isoformat()} for x in db.scalars(select(SendLog).where(SendLog.draft_id.in_(draft_ids)).order_by(SendLog.created_at.desc())).all()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(get_settings().cors_origins),
    allow_origin_regex=r"https://[a-zA-Z0-9-]+\.vercel\.app",
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    from .db import get_engine
    try:
        with get_engine().connect() as conn:
            conn.execute(select(1))
        return {"status": "ok", "database": "ok"}
    except Exception:
        log.exception("Health check could not reach the database")
        raise HTTPException(503, "Database is not ready")


@app.get("/api/config")
def read_config() -> dict:
    """Read-only. Feeds the TEST_MODE banner in the UI. There is deliberately
    no route that changes settings: TEST_MODE can only be set in .env."""
    return get_settings().public_dict()

