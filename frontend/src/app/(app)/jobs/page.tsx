import { redirect } from "next/navigation";

/** The job list is the home page. A link to one company's jobs keeps its company. */
export default async function OldJobsPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const keep = new URLSearchParams();
  for (const key of ["company_id", "company"]) {
    const value = params[key];
    if (typeof value === "string") keep.set(key, value);
  }
  redirect(keep.size ? `/?${keep}` : "/");
}
