import { BriefcaseBusiness, Building2, ChartNoAxesColumn, FileCheck2, FileText, Inbox, KanbanSquare, LayoutDashboard, Target, Users, type LucideIcon } from "lucide-react";
import { type Screen } from "./types";

export interface NavItem {
  id: Screen;
  label: string;
  description: string;
  icon: LucideIcon;
  // "main" items are the job-search workflow in the order you use it; "more" items are extras.
  group: "main" | "more";
}

export const NAV_ITEMS: NavItem[] = [
  { id: "overview", label: "Today", description: "Your next step", icon: LayoutDashboard, group: "main" },
  { id: "jobs", label: "Jobs", description: "Search and filter jobs", icon: BriefcaseBusiness, group: "main" },
  { id: "applications", label: "Applications", description: "Track every application", icon: KanbanSquare, group: "main" },
  { id: "resume", label: "Resume", description: "Tailor it to a job", icon: FileCheck2, group: "main" },
  { id: "email", label: "Inbox", description: "Replies and interviews", icon: Inbox, group: "main" },
  { id: "recommended", label: "Best matches", description: "Top jobs to act on", icon: Target, group: "more" },
  { id: "documents", label: "Cover letters", description: "Letters and form answers", icon: FileText, group: "more" },
  { id: "insights", label: "Progress", description: "How your search is going", icon: ChartNoAxesColumn, group: "more" },
  { id: "network", label: "Contacts", description: "Referrals and recruiters", icon: Users, group: "more" },
  { id: "coverage", label: "Job sources", description: "Which companies are read", icon: Building2, group: "more" },
];
