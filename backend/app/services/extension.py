"""Browser extension support: find the job behind a page, prepare tailored materials for it,
and build a fill plan for the form the user is looking at.

The extension fills fields and attaches files; it never submits. The rules for what may be
filled are exactly the application agent's (app.automation.mapping): profile values, saved
and confirmed answers, and documents generated from verified facts. Anything else, and every
sensitive question the user has not marked reusable, is left for the user.
"""

import hashlib
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import HttpUrl
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.common.profile import load_profile
from app.agents.cover_letter import agent as cover_letter_agent
from app.agents.resume import agent as resume_agent
from app.answers.context import mapping_context
from app.automation.fields import FormField
from app.automation.mapping import MappingResult, canonical_key, map_fields
from app.core.errors import ConflictError, NotFoundError, ValidationFailed
from app.core.ids import uuid7
from app.db.enums import ApplicationStatus, DocumentStatus, UserJobStateValue
from app.db.models import (
    Application,
    Company,
    CoverLetter,
    JobPosting,
    JobSource,
    ResumeVersion,
    UserJobState,
    UserPreferences,
    UserProfile,
)
from app.llm.provider import LLMProvider
from app.schemas.extension import (
    DocumentRef,
    FillEscalation,
    FillFile,
    FillPlanIn,
    FillPlanOut,
    FillValue,
    MaterialsOut,
    PageField,
    PageJob,
    ResolvedJob,
    Trigger,
)
from app.services import applications as apps
from app.services import essay_answers, general_answers
from app.services import jobs as job_store
from app.services.storage import Storage
from app.sources.base import NormalizedJob
from app.sources.normalize import detect_employment_type, detect_remote

SOURCE_KIND = "browser_extension"
API_PREFIX = "/api/v1"
APPLIED_STATES = {ApplicationStatus.APPLIED, ApplicationStatus.UNDER_REVIEW,
                  ApplicationStatus.INTERVIEW, ApplicationStatus.OFFER,
                  ApplicationStatus.REJECTED, ApplicationStatus.SUBMITTING,
                  ApplicationStatus.SUBMISSION_UNCERTAIN}


# ---- pause control ------------------------------------------------------------------------

async def ensure_allowed(session: AsyncSession, user_id: uuid.UUID, trigger: Trigger) -> None:
    """Automatic actions stop the moment the user pauses automation; a click still works."""
    if trigger != "auto":
        return
    prefs = await session.get(UserPreferences, user_id)
    if prefs is not None and prefs.automation_paused:
        raise ConflictError("Automation is paused. Resume it in the dashboard, or click Fill "
                            "in the extension to run it yourself.", code="automation_paused")


# ---- finding the job behind a page --------------------------------------------------------

TRACKING_PARAMS = re.compile(r"^(utm_\w+|gh_src|lever-source|lever-origin|source|src|ref|"
                             r"referrer|trk|trackingid|fbclid|gclid|mc_cid|mc_eid)$", re.I)


def clean_url(page_url: str) -> str:
    """The page URL without its fragment and tracking parameters. Parameters that identify
    the job (Greenhouse's gh_jid, for example) are kept."""
    parts = urlsplit(page_url)
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if not TRACKING_PARAMS.match(k)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme, parts.netloc.lower(), path, query, ""))


def url_candidates(page_url: str) -> list[str]:
    """Spellings under which the catalog may hold this page: as given without the fragment,
    without tracking parameters, without any query, and without a trailing /apply or
    /application (Lever, Ashby)."""
    parts = urlsplit(page_url)
    no_fragment = urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    cleaned = clean_url(page_url)
    c = urlsplit(cleaned)
    no_query = urlunsplit((c.scheme, c.netloc, c.path, "", ""))
    out = [no_fragment, cleaned, cleaned + "/", no_query, no_query + "/"]
    stripped = re.sub(r"/(apply|application)$", "", c.path)
    if stripped != c.path:
        out += [urlunsplit((c.scheme, c.netloc, stripped, "", "")),
                urlunsplit((c.scheme, c.netloc, stripped + "/", "", ""))]
    return list(dict.fromkeys(out))


GREENHOUSE_PATH = re.compile(r"^/(?:embed/job_app/?)?([A-Za-z0-9_-]+)/jobs/(\d+)(?:[/?#]|$)")
LEVER_PATH = re.compile(r"^/([A-Za-z0-9_.-]+)/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
                        r"[0-9a-f]{12})(?:/|$)", re.I)
SMARTRECRUITERS_PATH = re.compile(r"^/[^/]+/(\d{6,})(?:-[^/]*)?(?:/|$)")


def ats_job_ref(page_url: str) -> tuple[str, str] | None:
    """(source kind, the ATS's own job id) for a page on a known ATS, whatever the URL's
    spelling: boards.greenhouse.io and job-boards.greenhouse.io, tracking parameters, an
    /apply suffix, or a company careers page carrying ?gh_jid=. These are the same ids the
    Greenhouse and Lever sources store as source_job_id."""
    parts = urlsplit(page_url)
    host = (parts.hostname or "").lower()
    query = dict(parse_qsl(parts.query))
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        m = GREENHOUSE_PATH.match(parts.path)
        if m:
            return "greenhouse", m.group(2)
        token = query.get("token") or query.get("gh_jid")
        if token and token.isdigit():
            return "greenhouse", token
    gh_jid = query.get("gh_jid")
    if gh_jid and gh_jid.isdigit():  # a careers page embedding a Greenhouse job
        return "greenhouse", gh_jid
    if host == "jobs.ashbyhq.com":
        m = LEVER_PATH.match(parts.path)  # same shape: /{board}/{uuid}
        if m:
            return "ashby", m.group(2).lower()
    if host == "jobs.smartrecruiters.com":
        m = SMARTRECRUITERS_PATH.match(parts.path)  # /{company}/{posting id}-{slug}
        if m:
            return "smartrecruiters", m.group(1)
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        m = LEVER_PATH.match(parts.path)
        if m:
            return "lever", m.group(2).lower()
    return None


def page_source_id(page_url: str) -> str:
    ref = ats_job_ref(page_url)
    if ref:
        return f"{ref[0]}:{ref[1]}"  # one posting per ATS job, however the URL is spelled
    return hashlib.sha256(clean_url(page_url).encode()).hexdigest()[:40]


async def _extension_source(session: AsyncSession) -> JobSource:
    source = await session.scalar(select(JobSource).where(JobSource.kind == SOURCE_KIND))
    if source is None:
        source = JobSource(id=uuid7(), kind=SOURCE_KIND, display_name="Browser extension",
                           config={}, enabled=True, rate_limit_per_min=60,
                           terms_note="Pages the user opened in their own browser.")
        session.add(source)
        await session.flush()
    return source


async def _canonical(session: AsyncSession, posting: JobPosting) -> JobPosting:
    seen = {posting.id}
    while posting.duplicate_of_id is not None and posting.duplicate_of_id not in seen:
        nxt = await session.get(JobPosting, posting.duplicate_of_id)
        if nxt is None:
            break
        seen.add(nxt.id)
        posting = nxt
    return posting


async def find_job(session: AsyncSession, page_url: str) -> JobPosting | None:
    ref = ats_job_ref(page_url)
    if ref:
        kind, job_id = ref
        posting = await session.scalar(
            select(JobPosting).join(JobSource, JobSource.id == JobPosting.source_id)
            .where(or_(and_(JobSource.kind == kind, JobPosting.source_job_id == job_id),
                       and_(JobSource.kind == SOURCE_KIND,
                            JobPosting.source_job_id == f"{kind}:{job_id}")))
            .order_by(JobSource.kind == SOURCE_KIND, JobPosting.discovered_at))
        if posting is not None:
            return await _canonical(session, posting)
    candidates = url_candidates(page_url)
    rows = (await session.scalars(
        select(JobPosting).where(or_(JobPosting.canonical_url.in_(candidates),
                                     JobPosting.apply_url.in_(candidates)))
        .order_by(JobPosting.duplicate_of_id.is_not(None), JobPosting.discovered_at)
    )).all()
    if not rows:
        return None
    # Prefer a posting from a real source over one an extension user added.
    ext = await session.scalar(select(JobSource.id).where(JobSource.kind == SOURCE_KIND))
    rows = sorted(rows, key=lambda p: p.source_id == ext)
    return await _canonical(session, rows[0])


async def resolve_job(session: AsyncSession, user_id: uuid.UUID, page: PageJob) -> ResolvedJob:
    url = str(page.page_url)
    posting = await find_job(session, url)
    clean = HttpUrl(clean_url(url))
    created = False
    if posting is None:
        if not page.title or not page.company:
            raise ValidationFailed("This page is not a job we know, and the extension could not "
                                   "read its title and company. Open the job's own page first.")
        source = await _extension_source(session)
        now = datetime.now(UTC)
        text = (page.description_text or "").strip() or None
        outcome = await job_store.upsert_job(session, NormalizedJob(
            source=SOURCE_KIND, source_job_id=page_source_id(url),
            company_name=page.company.strip(), title=page.title.strip(),
            location=(page.location or "").strip() or None,
            remote_type=detect_remote(page.title, page.location, text),
            employment_type=detect_employment_type(page.title, text),
            description_text=text, canonical_url=clean, apply_url=clean,
        ), source, now)
        posting = await _canonical(session, outcome.posting)
        created = outcome.created
    state = await session.get(UserJobState, (user_id, posting.id))
    if state is None:
        session.add(UserJobState(user_id=user_id, job_posting_id=posting.id,
                                 state=UserJobStateValue.NEW))
    company = await session.get(Company, posting.company_id) if posting.company_id else None
    app = await _application(session, user_id, posting.id)
    await session.flush()
    return ResolvedJob(job_id=posting.id, title=posting.title,
                       company=company.name if company else None, created=created,
                       application_id=app.id if app else None,
                       application_status=ApplicationStatus(app.status) if app else None,
                       submitted_at=app.submitted_at if app else None)


async def _application(session: AsyncSession, user_id: uuid.UUID,
                       job_id: uuid.UUID) -> Application | None:
    return await session.scalar(select(Application).where(
        Application.user_id == user_id, Application.job_posting_id == job_id))


async def get_job(session: AsyncSession, job_id: uuid.UUID) -> JobPosting:
    job = await session.get(JobPosting, job_id)
    if job is None:
        raise NotFoundError("Job not found")
    return job


# ---- tailored materials -------------------------------------------------------------------

def _slug(text: str | None) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text or "").strip("_")


async def _base_filename(session: AsyncSession, user_id: uuid.UUID, kind: str) -> str:
    profile = await session.get(UserProfile, user_id)
    name = _slug(" ".join(x for x in (profile.first_name if profile else None,
                                      profile.last_name if profile else None) if x))
    label = "Resume" if kind == "resume" else "Cover_Letter"
    return f"{name}_{label}.docx" if name else f"{label}.docx"


async def resume_ref(session: AsyncSession, row: ResumeVersion, reused: bool) -> DocumentRef:
    return DocumentRef(kind="resume", id=row.id, status=DocumentStatus(row.status),
                       created_at=row.created_at, reused=reused,
                       filename=await _base_filename(session, row.user_id, "resume"),
                       download_path=f"{API_PREFIX}/resume-versions/{row.id}/download")


async def letter_ref(session: AsyncSession, row: CoverLetter, reused: bool) -> DocumentRef:
    return DocumentRef(kind="cover_letter", id=row.id, status=DocumentStatus(row.status),
                       created_at=row.created_at, reused=reused,
                       filename=await _base_filename(session, row.user_id, "cover_letter"),
                       download_path=f"{API_PREFIX}/cover-letters/{row.id}/download",
                       text_preview=row.content)


async def _latest_resume(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID,
                         approved_only: bool = False) -> ResumeVersion | None:
    q = select(ResumeVersion).where(ResumeVersion.user_id == user_id,
                                    ResumeVersion.job_posting_id == job_id)
    q = q.where(ResumeVersion.status == DocumentStatus.APPROVED) if approved_only else \
        q.where(ResumeVersion.status != DocumentStatus.REJECTED)
    # An approved version beats a newer draft: the user has already signed off on it.
    return await session.scalar(q.order_by(
        (ResumeVersion.status == DocumentStatus.APPROVED).desc(),
        ResumeVersion.created_at.desc()))


async def _latest_letter(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID,
                         approved_only: bool = False) -> CoverLetter | None:
    q = select(CoverLetter).where(CoverLetter.user_id == user_id,
                                  CoverLetter.job_posting_id == job_id)
    q = q.where(CoverLetter.status == DocumentStatus.APPROVED) if approved_only else \
        q.where(CoverLetter.status != DocumentStatus.REJECTED)
    return await session.scalar(q.order_by(
        (CoverLetter.status == DocumentStatus.APPROVED).desc(),
        CoverLetter.created_at.desc()))


async def materials(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID, *,
                    use_llm: bool, regenerate: bool, llm: LLMProvider,
                    storage: Storage) -> MaterialsOut:
    """Reuse this job's latest resume and cover letter, or generate them from verified facts.

    Generation is the Resume and Cover Letter agents' own path, including the truthfulness
    validator; documents start as drafts, as everywhere else."""
    await get_job(session, job_id)
    problems: list[str] = []
    resume = None if regenerate else await _latest_resume(session, user_id, job_id)
    resume_out = await resume_ref(session, resume, True) if resume else None
    if resume is None:
        try:
            out = await resume_agent.run(session, resume_agent.ResumeInput(
                user_id=user_id, job_id=job_id, use_llm=use_llm), llm, storage)
            row = await session.get(ResumeVersion, out.resume_version_id)
            assert row is not None
            await session.flush()
            resume_out = await resume_ref(session, row, False)
        except ValueError as exc:
            problems.append(f"Resume: {exc}")
    letter = None if regenerate else await _latest_letter(session, user_id, job_id)
    letter_out = await letter_ref(session, letter, True) if letter else None
    if letter is None:
        try:
            out_l = await cover_letter_agent.run(session, cover_letter_agent.CoverLetterInput(
                user_id=user_id, job_id=job_id, use_llm=use_llm), llm, storage)
            row_l = await session.get(CoverLetter, out_l.cover_letter_id)
            assert row_l is not None
            await session.flush()
            letter_out = await letter_ref(session, row_l, False)
        except ValueError as exc:
            problems.append(f"Cover letter: {exc}")
    return MaterialsOut(job_id=job_id, resume=resume_out, cover_letter=letter_out,
                        problems=problems)


# ---- fill plan ----------------------------------------------------------------------------

async def _pick_resume(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID | None,
                       version_id: uuid.UUID | None, allow_drafts: bool) -> ResumeVersion | None:
    if version_id is not None:
        row = await session.get(ResumeVersion, version_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("Resume version not found")
    elif job_id is not None:
        row = await _latest_resume(session, user_id, job_id, approved_only=not allow_drafts)
    else:
        return None
    if row is None or row.status == DocumentStatus.REJECTED:
        return None
    if row.status == DocumentStatus.DRAFT and not allow_drafts:
        return None
    return row


async def _pick_letter(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID | None,
                       letter_id: uuid.UUID | None, allow_drafts: bool) -> CoverLetter | None:
    if letter_id is not None:
        row = await session.get(CoverLetter, letter_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("Cover letter not found")
    elif job_id is not None:
        row = await _latest_letter(session, user_id, job_id, approved_only=not allow_drafts)
    else:
        return None
    if row is None or row.status == DocumentStatus.REJECTED:
        return None
    if row.status == DocumentStatus.DRAFT and not allow_drafts:
        return None
    return row


async def fill_plan(session: AsyncSession, user_id: uuid.UUID, body: FillPlanIn) -> FillPlanOut:
    if body.job_id is not None:
        await get_job(session, body.job_id)
    resume = await _pick_resume(session, user_id, body.job_id, body.resume_version_id,
                                body.allow_drafts)
    letter = await _pick_letter(session, user_id, body.job_id, body.cover_letter_id,
                                body.allow_drafts)
    resume_doc = await resume_ref(session, resume, True) if resume else None
    letter_doc = await letter_ref(session, letter, True) if letter else None
    job_row = await session.get(JobPosting, body.job_id) if body.job_id else None
    company_row = await session.get(Company, job_row.company_id) \
        if job_row and job_row.company_id else None
    ctx = await mapping_context(
        session, user_id, company=company_row.name if company_row else None,
        resume_path=f"resume:{resume.id}" if resume else None,
        cover_letter_path=f"cover_letter:{letter.id}" if letter else None,
        cover_letter_text=letter.content if letter else None)
    pairs = [(FormField(**f.model_dump(exclude={"max_length"})), f) for f in body.fields]
    waiting = [f.name for f, _ in pairs if body.documents_pending and _needs_documents(f)]
    pairs = [(f, page) for f, page in pairs if f.name not in waiting]
    mapping = map_fields([f for f, _ in pairs], ctx)
    general, uncovered = await _general_answers(session, user_id, body, pairs, mapping) \
        if body.general_answers else ([], {})

    values: list[FillValue] = []
    files: list[FillFile] = []
    for f in mapping.filled:
        if f.source == "document":
            doc = resume_doc if f.source_ref == "resume" else letter_doc
            assert doc is not None
            files.append(FillFile(name=f.name, label=f.label, document=doc))
        else:
            # The mapping calls cover-letter text "approved_cover_letter"; here it may be a
            # draft the user reviews on the page, so say what it is instead.
            source = "cover_letter" if f.source == "approved_cover_letter" else f.source
            values.append(FillValue(name=f.name, label=f.label, kind=f.kind, value=f.value,
                                    source=source, source_ref=f.source_ref,
                                    sensitive=f.sensitive))

    answered = {g.name for g in general}
    values += general
    escalations = [e for e in mapping.escalations if e.name not in answered]
    for e in escalations:
        if e.name in uncovered:
            e.reason = uncovered[e.name]
    answered_labels = {g.label for g in general}
    skipped = [label for label in mapping.skipped_optional if label not in answered_labels]

    used = {x.document.id for x in files}
    if letter_doc and any(v.source == "cover_letter" for v in values):
        used.add(letter_doc.id)
    notes: list[str] = []
    for doc in (resume_doc, letter_doc):
        if doc and doc.id in used and doc.status == DocumentStatus.DRAFT:
            label = "resume" if doc.kind == "resume" else "cover letter"
            notes.append(f"The tailored {label} is a draft you have not approved yet. Review it "
                         "before you submit.")

    app = await _application(session, user_id, body.job_id) if body.job_id else None
    applied = app is not None and ApplicationStatus(app.status) in APPLIED_STATES
    common = [g for g in general if g.source == general_answers.SOURCE]
    drafts = [g for g in general if g.source == essay_answers.SOURCE]
    if common:
        notes.append(f"Answered {len(common)} common question{'s' if len(common) != 1 else ''}"
                     " with general answers. Read them before you submit.")
    if drafts:
        notes.append(f"Drafted {len(drafts)} written answer{'s' if len(drafts) != 1 else ''} "
                     "from your verified experience. Check and edit them before you submit.")
    if applied:
        notes.insert(0, "You already applied to this job. Check before submitting again.")
    return FillPlanOut(
        values=values, files=files,
        escalations=[FillEscalation(name=e.name, label=e.label, reason=e.reason,
                                    required=e.required, sensitive=e.sensitive,
                                    always_ask=e.always_ask)
                     for e in escalations],
        skipped_optional=skipped, waiting=waiting,
        complete=not waiting and not any(e.required for e in escalations),
        already_applied=applied, submitted_at=app.submitted_at if app else None, notes=notes)


def _needs_documents(f: FormField) -> bool:
    """Fields the mapping fills from the tailored resume or cover letter."""
    key = canonical_key(f)
    if f.kind == "file":
        return key in ("resume", "cover_letter")
    return f.kind == "textarea" and (key == "cover_letter" or (key == "motivation"
                                                               and f.required))


async def _general_answers(session: AsyncSession, user_id: uuid.UUID, body: FillPlanIn,
                           pairs: list[tuple[FormField, PageField]],
                           mapping: MappingResult) -> tuple[list[FillValue], dict[str, str]]:
    """General answers and drafted written answers, plus, for written questions the verified
    facts do not cover, why they are left for the user."""
    filled = {f.name for f in mapping.filled}
    open_fields = [(f, page) for f, page in pairs if f.name not in filled]
    uncovered: dict[str, str] = {}
    if not open_fields:
        return [], uncovered
    profile = await load_profile(session, user_id)
    job = await session.get(JobPosting, body.job_id) if body.job_id else None
    company_row = await session.get(Company, job.company_id) if job and job.company_id else None
    out: list[FillValue] = []
    for f, page in open_fields:
        company = company_row.name if company_row else None
        ga = general_answers.answer(f, profile, job, company, page.max_length)
        if ga is not None:
            out.append(FillValue(name=f.name, label=f.label, kind=f.kind, value=ga.value,
                                 source=general_answers.SOURCE, source_ref=ga.kind,
                                 sensitive=general_answers.is_demographic(f)))
        elif essay_answers.is_essay(f, page.max_length):
            d = essay_answers.draft(f, profile, company, page.max_length)
            if d.value:
                out.append(FillValue(name=f.name, label=f.label, kind=f.kind, value=d.value,
                                     source=essay_answers.SOURCE, source_ref="essay"))
            elif d.reason:
                uncovered[f.name] = d.reason
    return out, uncovered


# ---- recording the user's own submission --------------------------------------------------

async def mark_applied(session: AsyncSession, user_id: uuid.UUID, job_id: uuid.UUID, *,
                       resume_version_id: uuid.UUID | None, cover_letter_id: uuid.UUID | None,
                       page_url: str | None, note: str | None) -> Application:
    await get_job(session, job_id)
    app = await apps.get_or_create(session, user_id, job_id, "user")
    await session.flush()
    owner = f"user:{user_id}"
    if not await apps.acquire_lock(session, app.id, owner):
        raise ConflictError("This application is being processed by an agent; try again shortly")
    if resume_version_id is not None and app.resume_version_id is None:
        row = await session.get(ResumeVersion, resume_version_id)
        if row is not None and row.user_id == user_id:
            app.resume_version_id = row.id
    if cover_letter_id is not None and app.cover_letter_id is None:
        row_l = await session.get(CoverLetter, cover_letter_id)
        if row_l is not None and row_l.user_id == user_id:
            app.cover_letter_id = row_l.id
    evidence: dict[str, str] = {"via": SOURCE_KIND}
    if page_url:
        evidence["page_host"] = urlsplit(page_url).hostname or ""
    if note:
        evidence["note"] = note
    await apps.mark_applied_manually(session, app, evidence)
    await apps.release_lock(session, app.id, owner)
    return app
