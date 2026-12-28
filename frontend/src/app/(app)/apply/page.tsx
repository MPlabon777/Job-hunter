import { redirect } from "next/navigation";

/** Easy apply is now part of the job list; old links and home screen icons still work. */
export default function EasyApplyPage() {
  redirect("/");
}
