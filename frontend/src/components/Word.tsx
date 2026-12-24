import { useId } from "react";
import type { Shape } from "../cut/shapes";
import { WORDS } from "../cut/words";

/**
 * Half of a giant word, drawn flat and stretched to its box. It is decoration:
 * the same word is always written as text next to it.
 */
export function HalfWord({
  shape,
  side,
}: {
  shape: Shape;
  side: "up" | "down";
}) {
  const id = useId();
  const { words, shift, slice, hatched } = shape;
  const up = side === "up";
  const pair = words[1] !== undefined;
  const word = (up ? words[0] : words[1]) ?? words[0];
  const margin = 12 + Math.max(...shift.map(Math.abs)) * 4.5;
  const width = (1000 - margin * 2) / 1000;
  const hatch = hatched && !up;

  const letters = (by: number) => (
    <path
      d={WORDS[word]}
      transform={`translate(${margin + by * 10} ${pair && !up ? 100 : 0}) scale(${width} ${pair ? 0.5 : 1})`}
      className={hatch ? "hatched" : undefined}
      style={hatch ? { fill: `url(#${id})` } : undefined}
      vectorEffect="non-scaling-stroke"
    />
  );

  return (
    <svg
      viewBox={up ? "0 0 1000 100" : "0 100 1000 100"}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      {hatch && (
        <defs>
          <pattern
            id={id}
            width="9"
            height="9"
            patternUnits="userSpaceOnUse"
            patternTransform="skewX(-30)"
          >
            <rect width="4.5" height="9" />
          </pattern>
        </defs>
      )}
      {up || slice === 0 ? (
        letters(up ? shift[0] : shift[1])
      ) : (
        <>
          <Band from={100} to={100 + slice * 100}>
            {letters(shift[2])}
          </Band>
          <Band from={100 + slice * 100} to={200}>
            {letters(shift[1])}
          </Band>
        </>
      )}
    </svg>
  );
}

function Band({
  from,
  to,
  children,
}: {
  from: number;
  to: number;
  children: React.ReactNode;
}) {
  return (
    <svg
      x="0"
      y={from}
      width="1000"
      height={to - from}
      viewBox={`0 ${from} 1000 ${to - from}`}
      preserveAspectRatio="none"
    >
      {children}
    </svg>
  );
}
