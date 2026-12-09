import type { SVGProps } from 'react';

interface IconProps extends SVGProps<SVGSVGElement> {
  size?: number;
}

function SvgIcon({ size = 16, children, ...rest }: IconProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      {...rest}
    >
      {children}
    </svg>
  );
}

export const TorchIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M12 3c2.2 2.4 3.4 4.2 3.4 6.1a3.4 3.4 0 1 1-6.8 0C8.6 7.2 9.8 5.4 12 3Z" />
    <path d="M9.5 13h5l-1.1 8h-2.8l-1.1-8Z" />
    <path d="M8.5 13h7" />
  </SvgIcon>
);

export const CheckIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M5 12.5 9.5 17 19 7.5" />
  </SvgIcon>
);

export const LockIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <rect x="5" y="11" width="14" height="9" rx="2" />
    <path d="M8 11V7a4 4 0 0 1 8 0v4" />
  </SvgIcon>
);

export const RefreshIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M20 11a8 8 0 0 0-14.2-4.8L4 8" />
    <path d="M4 4v4h4" />
    <path d="M4 13a8 8 0 0 0 14.2 4.8L20 16" />
    <path d="M20 20v-4h-4" />
  </SvgIcon>
);

export const ScanIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M7 12h10" />
  </SvgIcon>
);

export const CopyIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <rect x="9" y="9" width="11" height="11" rx="2" />
    <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
  </SvgIcon>
);

export const AlertIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M12 3 2.8 19a1 1 0 0 0 .87 1.5h16.66a1 1 0 0 0 .87-1.5L12 3Z" />
    <path d="M12 9v4.5M12 17h.01" />
  </SvgIcon>
);

export const ShieldIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M12 3 5 6v6c0 4.5 3 7.8 7 9 4-1.2 7-4.5 7-9V6l-7-3Z" />
  </SvgIcon>
);

export const SwordIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M14.5 4.5 19.5 9.5 9 20H4v-5L14.5 4.5Z" />
    <path d="M12.5 6.5 17.5 11.5" />
  </SvgIcon>
);

export const MapIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M3 6.5 9 4l6 2.5L21 4v13.5L15 20l-6-2.5L3 20V6.5Z" />
    <path d="M9 4v13.5M15 6.5V20" />
  </SvgIcon>
);

export const CastleIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M4 20V8h4v3h3V6h2v5h3V8h4v12H4Z" />
    <path d="M10 20v-4a2 2 0 0 1 4 0v4" />
  </SvgIcon>
);

export const ChartIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M4 19h16M6 15l4.5-4.5 3.5 3L19 7" />
  </SvgIcon>
);

export const BagIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M6 8h12l1 12H5L6 8Z" />
    <path d="M9 8V6a3 3 0 0 1 6 0v2" />
  </SvgIcon>
);

export const SkullIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M12 4a7 7 0 0 0-7 7c0 2.5 1.3 4.3 3 5.3V19h8v-2.7c1.7-1 3-2.8 3-5.3a7 7 0 0 0-7-7Z" />
    <circle cx="9.5" cy="11.5" r="1" />
    <circle cx="14.5" cy="11.5" r="1" />
  </SvgIcon>
);

export const CloseIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M6 6 18 18M18 6 6 18" />
  </SvgIcon>
);

export const BookIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v17H6.5A2.5 2.5 0 0 0 4 22V5.5Z" />
    <path d="M8 7h8M8 11h6" />
  </SvgIcon>
);

export const SearchIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <circle cx="11" cy="11" r="6.5" />
    <path d="m16 16 4.5 4.5" />
  </SvgIcon>
);

export const BellIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M6 9a6 6 0 1 1 12 0c0 5 2 6.5 2 6.5H4s2-1.5 2-6.5Z" />
    <path d="M10 19a2 2 0 0 0 4 0" />
  </SvgIcon>
);

export const SunIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <circle cx="12" cy="12" r="4" />
    <path d="M12 2.5v2M12 19.5v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2.5 12h2M19.5 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
  </SvgIcon>
);

export const MoonIcon = (p: IconProps) => (
  <SvgIcon {...p}>
    <path d="M20 14.5A8 8 0 0 1 9.5 4a8.2 8.2 0 1 0 10.5 10.5Z" />
  </SvgIcon>
);
