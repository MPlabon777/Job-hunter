// Mirrors the FastAPI response models (backend/app/schemas). Keep in sync.

export type AutomationMode = "research_only" | "assisted" | "autonomous";
export type DocumentStatus = "draft" | "approved" | "rejected";
export type ApplicationStatus =
  | "discovered" | "shortlisted" | "analyzed" | "materials_prepared" | "pending_approval"
  | "ready_to_submit" | "submitting" | "applied" | "submission_uncertain" | "under_review"
  | "interview" | "rejected" | "offer" | "withdrawn" | "failed" | "closed";

export interface User { id: string; email: string; is_active: boolean; created_at: string }
export interface Token { access_token: string; token_type: string; expires_in: number }

export interface Profile {
  first_name: string | null; last_name: string | null; headline: string | null;
  contact_email: string | null; phone: string | null; location: string | null;
  linkedin_url: string | null; portfolio_url: string | null; summary: string | null;
  updated_at: string;
}

export type FactKind = "contact" | "summary" | "job" | "bullet" | "skill" | "education"
  | "certification" | "project" | "metric" | "language";
export interface Fact {
  id: string; kind: FactKind; status: "extracted" | "verified" | "rejected";
  payload: Record<string, unknown>; parent_id: string | null; source_resume_id: string | null;
  source_span: string | null; position: number; verified_at: string | null;
}

export interface VerifiedAnswer {
  id: string; question_key: string; question_text: string; answer: string;
  sensitive: boolean; reuse_allowed: boolean; confirmed_at: string;
}

export interface Resume {
  id: string; filename: string; content_type: string; size_bytes: number; sha256: string;
  is_original: boolean; parsed_at: string | null; parse_error: string | null; created_at: string;
}
export interface ParseSummary {
  resume_id: string; facts_created: number; facts_by_kind: Record<string, number>;
  contact_fields_found: string[]; profile_fields_filled: string[]; unparsed_lines: number;
}

export type Tone = "informal" | "neutral" | "formal";
export interface Preferences {
  target_titles: string[]; related_titles: string[]; preferred_industries: string[];
  locations: string[]; work_modes: string[]; employment_types: string[];
  seniority: string | null; min_salary: string | null; salary_currency: string;
  excluded_companies: string[]; excluded_industries: string[]; min_match_score: number;
  freshness_days: number; us_jobs_only: boolean; require_posting_date: boolean; excluded_title_words: string[]; automation_mode: AutomationMode; daily_application_limit: number;
  total_application_limit: number | null; automation_paused: boolean;
  score_weights: Record<string, number>; notification_settings: Record<string, unknown>;
  cover_letter_tone: Tone;
}
export interface AutomationState {
  automation_mode: AutomationMode; automation_paused: boolean;
  daily_application_limit: number; total_application_limit: number | null;
  auto_prepare_applications: boolean; auto_approve_documents: boolean;
  max_auto_prepare_per_run: number;
  live_submission_enabled: boolean; used_today: number;
}
export interface NotificationSettings {
  email_enabled: boolean; email_types: string[]; digest: "off" | "daily" | "weekly";
  push_types: string[]; interview_reminders: boolean;
}
export interface PushSettings { configured: boolean; host: string | null; protected: boolean }
export interface AgentHealth {
  agent: string; state: "ok" | "degraded" | "failing"; last_success_at: string | null;
  last_failure_at: string | null; failures_24h: number; successes_24h: number; running: number;
}
export interface SystemHealth {
  status: "ok" | "degraded"; database: string; redis: string; worker: string;
  worker_heartbeat_age_seconds: number | null; agents: AgentHealth[]; checked_at: string;
}

export interface Job {
  id: string; title: string; company: string | null; location: string | null;
  remote_type: string | null; employment_type: string | null; salary_min: string | null;
  salary_max: string | null; salary_currency: string | null; posted_at: string | null;
  discovered_at: string; status: "active" | "closed" | "unknown"; source: string;
  canonical_url: string; apply_url: string | null; required_skills: string[];
  state: "new" | "shortlisted" | "dismissed" | "excluded"; freshness: string;
  attribution: string | null; match_score: number | null; match_category: string | null;
}
export interface JobDetail extends Job {
  description_text: string | null; description_html: string | null;
  experience_requirements: string | null; duplicates: Record<string, string>[];
}

export interface Criterion { score: number; weight: number; evidence: string[]; missing_information: string[] }
export interface Match {
  job_posting_id: string; hard_filter_passed: boolean; rejection_reasons: string[];
  score: number | null; category: string; criteria: Record<string, Criterion>;
  explanation: Record<string, unknown>; weights_version: string; model: string | null;
  created_at: string;
}
export interface Analysis {
  id: string; job_posting_id: string; summary: string | null;
  requirements: { required?: string[]; preferred?: string[] }; responsibilities: string[];
  matched: string[]; missing: string[]; company_research: Record<string, unknown>;
  legitimacy_flags: string[]; evidence_urls: string[]; model: string | null; created_at: string;
}

export interface ResumeBullet { text: string; fact_ids: string[]; original_text?: string }
export interface ResumeContent {
  header: { name: string | null; headline: string | null; location: string | null;
    email: string | null; phone: string | null; linkedin: string | null };
  summary: { text: string; fact_ids: string[] };
  skills: { category: string; items: string[]; fact_ids: string[] }[];
  experience: { fact_id: string; title: string | null; company: string | null;
    start: string | null; end: string | null; bullets: ResumeBullet[] }[];
  projects: { fact_id: string; name: string | null; technologies: string[]; bullets: ResumeBullet[] }[];
  education: { fact_id: string; degree: string | null; institution: string | null; details: string | null }[];
  certifications: { fact_id: string; text: string }[];
  languages: { fact_id: string; text: string }[];
  target_job: { id: string; title: string };
}
export interface ResumeVersion {
  id: string; resume_id: string; job_posting_id: string | null; content: ResumeContent;
  fact_ids: string[]; model: string | null; prompt_version: string | null;
  status: DocumentStatus; decided_at: string | null; created_at: string;
}
export interface CoverLetter {
  id: string; job_posting_id: string | null; content: string; fact_ids: string[];
  tone: string | null; model: string | null; prompt_version: string | null;
  status: DocumentStatus; decided_at: string | null; created_at: string;
}

export interface Application {
  id: string; job_posting_id: string; job_title: string | null; company: string | null;
  status: ApplicationStatus; resume_version_id: string | null; cover_letter_id: string | null;
  ats_type: string | null; submitted_at: string | null; confirmation: Record<string, unknown>;
  created_at: string; updated_at: string;
  needs_you?: boolean;
}
export interface ApplicationEvent {
  from_status: string | null; to_status: string; actor: string;
  evidence: Record<string, unknown>; created_at: string;
}
export interface Approval {
  id: string; kind: string; payload_snapshot: Record<string, unknown>; snapshot_hash: string;
  status: string; decided_at: string | null; created_at: string;
}
export interface ApplicationDetail extends Application {
  events: ApplicationEvent[]; approvals: Approval[];
}
export interface PipelineResult {
  application: Application; status: string; halt_reason: string | null; steps: string[];
  score: number | null;
}

export interface AgentRun {
  id: string; agent: string; status: string; thread_id: string | null;
  started_at: string | null; finished_at: string | null; tokens_in: number; tokens_out: number;
  summary: Record<string, unknown>; error: string | null;
}
export interface AgentLog { level: string; message: string; data: Record<string, unknown>; created_at: string }
export interface AgentRunDetail extends AgentRun { logs: AgentLog[] }

export interface Notification {
  id: string; type: string; title: string; body: string | null; link: string | null;
  read_at: string | null; created_at: string;
}
export interface WatchCompany {
  id: string; name: string; ats_type: string | null; ats_board_token: string | null;
  board_status: string; board_checked_at: string | null;
}
export interface Summary {
  days: number; jobs_discovered: number; jobs_by_state: Record<string, number>;
  matches_by_category: Record<string, number>; average_score: number | null;
  score_histogram: Record<string, number>; applications_by_status: Record<string, number>;
  applications_submitted: number; pending_approvals: number;
  agent_runs_by_status: Record<string, number>; agent_runs_by_agent: Record<string, number>;
  tokens: { input: number; output: number }; unread_notifications: number;
}

export interface ApplicationAnswer {
  id: string; field_label: string; field_type: string; answer: string | null;
  source: string; source_ref: string | null; sensitive: boolean;
}

export interface ProfileQuestion {
  key: string; group: string; group_label: string; prompt: string;
  input: "yes_no" | "choice" | "text" | "number"; choices: string[]; sensitive: boolean;
  help: string | null; answer: string | null; suggestion: string | null;
}
export interface AnswerProfile {
  questions: ProfileQuestion[]; answered: number; total: number;
  custom: { key: string; question: string; answer: string; sensitive: boolean; confirmed_at: string }[];
}
export interface InboxQuestion {
  id: string; question: string; kind: string; options: string[]; key: string | null;
  prompt: string | null; sensitive: boolean; always_ask: boolean; reason: string;
  applications: { id: string; job_title: string; company: string | null }[];
}

export type EasyStage = "working" | "review" | "documents" | "question" | "by_hand" | "unconfirmed"
  | "sent" | "stopped";
export interface EasyMatch {
  job_id: string; title: string; company: string | null; location: string | null;
  remote_type: string | null; salary_min: string | null; salary_max: string | null;
  salary_currency: string | null; freshness: string; score: number | null;
  matched: string[]; not_shown: string[]; one_tap: boolean; by_hand_reason: string | null;
  apply_url: string; liked: boolean; like_reasons: string[];
}
export interface EasyItem {
  application_id: string; job_id: string; title: string; company: string | null;
  stage: EasyStage; detail: string | null; url: string | null; can_retry: boolean;
  updated_at: string;
}
export interface EasyApply {
  mode: AutomationMode; paused: boolean; sends_unseen: boolean; has_verified_facts: boolean;
  live_submission_enabled: boolean; used_today: number; daily_limit: number;
  matches: EasyMatch[]; more_matches: number; items: EasyItem[];
  cover_letter_tone: Tone;
}
export interface EasyStarted { started: string[]; review_first: string[]; skipped: { job_id: string; reason: string }[] }
export interface FeedJob extends EasyMatch {
  posted_at: string | null; discovered_at: string; employment_type: string | null;
  company_id: string | null; source: string; attribution: string | null;
  outside: string[];  // the user's rules this job misses
}
export interface Feed {
  jobs: FeedJob[]; more: number; shown_for_days: number; titles: string[];
  last_search: { at: string; running: boolean; seen: number; new: number; errors: number } | null;
}

export interface Interview {
  id: string; application_id: string; job_id: string; job_title: string; company: string | null;
  status: ApplicationStatus; starts_at: string; duration_minutes: number; kind: string;
  place: string | null; notes: string | null;
}
export interface PrepQuestion {
  question: string; why: string; group: "skills" | "gaps" | "about you" | "this job";
  evidence: { fact_id: string; text: string }[]; talking_point: string | null; tip: string | null;
}
export interface Prep {
  job_id: string; questions: PrepQuestion[]; ask_them: string[]; model: string | null;
  created_at: string;
}
export interface PracticeFeedback { good: string[]; improve: string[]; used_llm: boolean }
export interface ResumeScore {
  score: number; jobs_compared: number;
  items: { key: string; label: string; points: number; max_points: number; tip: string | null; examples: string[] }[];
  demand: { skill: string; percent: number; have: boolean }[];
}
export interface PayRange { title: string; postings: number; median: number; low: number; high: number }
export interface Salaries {
  currency: string; days: number; postings: number; overall: PayRange | null; titles: PayRange[];
}
export interface CompanyRow {
  id: string; name: string; open_jobs: number; best_score: number | null; median_pay: number | null;
  followed: boolean; can_follow: boolean;
}
