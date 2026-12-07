export interface OptionVisual {
  label: string;
  shapeName: string;
  bgClass: string;
  borderClass: string;
}

// High-contrast WCAG AA option styles + distinct shapes for color-blind accessibility
export const OPTION_VISUALS: OptionVisual[] = [
  {
    label: "A",
    shapeName: "Circle",
    bgClass: "bg-indigo-700 hover:bg-indigo-800 text-white",
    borderClass: "border-indigo-900",
  },
  {
    label: "B",
    shapeName: "Triangle",
    bgClass: "bg-teal-700 hover:bg-teal-800 text-white",
    borderClass: "border-teal-950",
  },
  {
    label: "C",
    shapeName: "Diamond",
    bgClass: "bg-amber-700 hover:bg-amber-800 text-white",
    borderClass: "border-amber-950",
  },
  {
    label: "D",
    shapeName: "Square",
    bgClass: "bg-rose-700 hover:bg-rose-800 text-white",
    borderClass: "border-rose-950",
  },
  {
    label: "E",
    shapeName: "Star",
    bgClass: "bg-purple-700 hover:bg-purple-800 text-white",
    borderClass: "border-purple-950",
  },
  {
    label: "F",
    shapeName: "Hexagon",
    bgClass: "bg-sky-700 hover:bg-sky-800 text-white",
    borderClass: "border-sky-950",
  },
];

export function OptionShape({ index }: { index: number }) {
  const shape = index % 6;
  return (
    <svg
      viewBox="0 0 24 24"
      className="h-6 w-6 shrink-0"
      fill="currentColor"
      aria-hidden="true"
    >
      {shape === 0 ? <circle cx="12" cy="12" r="9" /> : null}
      {shape === 1 ? <polygon points="12,3 22,20 2,20" /> : null}
      {shape === 2 ? <polygon points="12,2 22,12 12,22 2,12" /> : null}
      {shape === 3 ? <rect x="4" y="4" width="16" height="16" rx="2" /> : null}
      {shape === 4 ? (
        <polygon points="12,2 15,9 22,9.5 16.5,14.5 18.2,21.5 12,17.8 5.8,21.5 7.5,14.5 2,9.5 9,9" />
      ) : null}
      {shape === 5 ? <polygon points="12,2 21,7 21,17 12,22 3,17 3,7" /> : null}
    </svg>
  );
}
