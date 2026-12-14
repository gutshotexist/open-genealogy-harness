import type { ReactNode } from "react";

function Icon({ children, filled = false }: { children: ReactNode; filled?: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className="icon"
      viewBox="0 0 24 24"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

export const SearchIcon = () => <Icon><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4" /></Icon>;
export const ChevronLeft = () => <Icon><path d="m15 18-6-6 6-6" /></Icon>;
export const ChevronRight = () => <Icon><path d="m9 18 6-6-6-6" /></Icon>;
export const ChevronDown = () => <Icon><path d="m7 10 5 5 5-5" /></Icon>;
export const FolderIcon = () => <Icon><path d="M3 6.5h6l2 2h10v10.5H3z" /><path d="M3 6.5V5h7l2 2" /></Icon>;
export const ShieldIcon = () => <Icon><path d="M12 3 5 6v5c0 4.6 2.8 8.2 7 10 4.2-1.8 7-5.4 7-10V6z" /><path d="m9 12 2 2 4-5" /></Icon>;
export const FileIcon = () => <Icon><path d="M6 3h8l4 4v14H6z" /><path d="M14 3v5h5M9 12h6M9 16h6" /></Icon>;
export const UsersIcon = () => <Icon><circle cx="9" cy="8" r="3" /><path d="M3 20c0-4 2.5-6 6-6s6 2 6 6M16 5.5a3 3 0 0 1 0 5.5M17 14c2.5.5 4 2.4 4 5" /></Icon>;
export const BellIcon = () => <Icon><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></Icon>;
export const PlusIcon = () => <Icon><path d="M12 5v14M5 12h14" /></Icon>;
export const MoreIcon = () => <Icon filled><circle cx="5" cy="12" r="1.2" stroke="none" /><circle cx="12" cy="12" r="1.2" stroke="none" /><circle cx="19" cy="12" r="1.2" stroke="none" /></Icon>;
export const CloseIcon = () => <Icon><path d="m6 6 12 12M18 6 6 18" /></Icon>;
export const ExternalIcon = () => <Icon><path d="M14 4h6v6M20 4l-9 9" /><path d="M18 13v7H4V6h7" /></Icon>;
export const SaveIcon = () => <Icon><path d="M5 4h12l3 3v13H4V4z" /><path d="M8 4v6h8V4M8 20v-6h8v6" /></Icon>;
export const CompareIcon = () => <Icon><path d="M4 5h6v14H4zM14 5h6v14h-6M10 12h4" /></Icon>;
export const CheckIcon = () => <Icon><path d="m5 12 4 4L19 6" /></Icon>;
export const ZoomIn = () => <Icon><circle cx="10" cy="10" r="6" /><path d="M10 7v6M7 10h6M15 15l5 5" /></Icon>;
export const ZoomOut = () => <Icon><circle cx="10" cy="10" r="6" /><path d="M7 10h6M15 15l5 5" /></Icon>;
export const HandIcon = () => <Icon><path d="M7 11V7a1.5 1.5 0 0 1 3 0v4-6a1.5 1.5 0 0 1 3 0v6-5a1.5 1.5 0 0 1 3 0v6-3a1.5 1.5 0 0 1 3 0v6c0 4-3 6-7 6-3 0-5-2-7-5l-2-3a1.7 1.7 0 0 1 3-1l1 1" /></Icon>;
export const HomeIcon = () => <Icon><path d="m3 11 9-8 9 8" /><path d="M5 10v10h14V10M9 20v-6h6v6" /></Icon>;
export const SettingsIcon = () => <Icon><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.8 1.8 0 0 0 .36 2l.05.05-2.76 2.76-.05-.05a1.8 1.8 0 0 0-2-.36 1.8 1.8 0 0 0-1.1 1.65V21H10v-.07A1.8 1.8 0 0 0 8.9 19.3a1.8 1.8 0 0 0-2 .36l-.05.05-2.76-2.76.05-.05a1.8 1.8 0 0 0 .36-2A1.8 1.8 0 0 0 2.85 14H2v-4h.85A1.8 1.8 0 0 0 4.5 8.9a1.8 1.8 0 0 0-.36-2l-.05-.05 2.76-2.76.05.05a1.8 1.8 0 0 0 2 .36A1.8 1.8 0 0 0 10 2.85V2h4v.85a1.8 1.8 0 0 0 1.1 1.65 1.8 1.8 0 0 0 2-.36l.05-.05 2.76 2.76-.05.05a1.8 1.8 0 0 0-.36 2A1.8 1.8 0 0 0 21.15 10H22v4h-.85A1.8 1.8 0 0 0 19.4 15Z" /></Icon>;
export const StarIcon = () => <Icon><path d="m12 3 2.7 5.5 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z" /></Icon>;
export const SortIcon = () => <Icon><path d="m8 9 4-4 4 4M16 15l-4 4-4-4" /></Icon>;
export const CalendarIcon = () => <Icon><path d="M4 5h16v16H4zM8 3v4M16 3v4M4 10h16" /></Icon>;
export const MenuIcon = () => <Icon><path d="M4 7h16M4 12h16M4 17h16" /></Icon>;
