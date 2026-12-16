import { BriefcaseBusiness, Building2, TrendingUp, FileText, Target, ClipboardList, FileCheck2, LayoutDashboard, Mail, Users, type LucideIcon } from "lucide-react";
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
  { id: "overview", label: "Start here", description: "Your next step", icon: LayoutDashboard, group: "main" },
  { id: "jobs", label: "Find jobs", description: "Search and filter jobs", icon: BriefcaseBusiness, group: "main" },
  { id: "resume", label: "Resume", description: "Tailor it to a job", icon: FileCheck2, group: "main" },
  { id: "applications", label: "My applications", description: "Track every application", icon: ClipboardList, group: "main" },
  { id: "email", label: "Email updates", description: "Replies and interviews", icon: Mail, group: "main" },
  { id: "recommended", label: "Best matches", description: "Top jobs to act on", icon: Target, group: "more" },
  { id: "documents", label: "Cover letters", description: "Letters and form answers", icon: FileText, group: "more" },
  { id: "insights", label: "Progress", description: "How your search is going", icon: TrendingUp, group: "more" },
  { id: "network", label: "Contacts", description: "Referrals and recruiters", icon: Users, group: "more" },
  { id: "coverage", label: "Job sources", description: "Which companies are read", icon: Building2, group: "more" },
];
