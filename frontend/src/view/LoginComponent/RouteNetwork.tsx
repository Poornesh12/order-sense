import { brand } from '../../styles/theme';

/** Decorative illustration: delivery routes fanning out from the commissary. */
export default function RouteNetwork() {
  const stops = [
    [70, 70],
    [150, 40],
    [250, 85],
    [330, 55],
    [60, 190],
    [120, 280],
    [300, 210],
    [360, 300],
    [210, 330],
    [40, 340],
    [380, 150],
  ];
  const hub = [210, 195];
  return (
    <svg
      viewBox="0 0 420 380"
      width="100%"
      height="100%"
      aria-hidden="true"
      style={{ overflow: 'visible' }}
    >
      <defs>
        <radialGradient id="hubGlow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor={brand.lime} stopOpacity="0.45" />
          <stop offset="100%" stopColor={brand.lime} stopOpacity="0" />
        </radialGradient>
      </defs>
      {stops.map(([x, y], i) => (
        <path
          key={`p${i}`}
          d={`M${hub[0]} ${hub[1]} Q ${(hub[0] + x) / 2 + (i % 2 ? 30 : -30)} ${(hub[1] + y) / 2} ${x} ${y}`}
          fill="none"
          stroke="rgba(255,255,255,0.18)"
          strokeWidth="1.5"
          strokeDasharray="4 6"
        >
          <animate
            attributeName="stroke-dashoffset"
            from="40"
            to="0"
            dur={`${3 + (i % 4)}s`}
            repeatCount="indefinite"
          />
        </path>
      ))}
      <circle cx={hub[0]} cy={hub[1]} r="70" fill="url(#hubGlow)" />
      {stops.map(([x, y], i) => (
        <g key={`s${i}`}>
          <circle cx={x} cy={y} r="9" fill="rgba(165,207,79,0.16)" />
          <circle
            cx={x}
            cy={y}
            r="4.5"
            fill={i % 3 === 0 ? brand.lime : '#ffffff'}
            opacity={i % 3 === 0 ? 1 : 0.85}
          />
        </g>
      ))}
      <rect x={hub[0] - 20} y={hub[1] - 20} width="40" height="40" rx="11" fill={brand.lime} />
      <path
        d={`M${hub[0] - 9} ${hub[1] + 6}c0-8 18-5 18-13`}
        stroke={brand.navy}
        strokeWidth="3"
        fill="none"
        strokeLinecap="round"
      />
      <circle cx={hub[0] - 9} cy={hub[1] + 6} r="3.5" fill={brand.navy} />
      <circle cx={hub[0] + 9} cy={hub[1] - 7} r="3.5" fill={brand.navy} />
    </svg>
  );
}
