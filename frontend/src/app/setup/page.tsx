import { redirect } from "next/navigation";

/** The setup page lives in the admin area. */
export default function SetupPage() {
    redirect("/admin/directory");
}
