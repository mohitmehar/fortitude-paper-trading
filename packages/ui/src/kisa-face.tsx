/**
 * Kisa, the four-leaf clover who is Fortitude's companion. One drawing for the
 * whole product: the design's `face()` in docs/design/kisa/kisa.js, with the
 * onboarding face's accessible-name option.
 *
 * The leaves and stem use the `kisa` tokens; the face's own small colours
 * (cheeks, eyes) are part of the illustration rather than the palette.
 */

const LEAF =
  'M0 -4 C-4 -12 -26 -18 -24 -34 C-23 -44 -10 -46 0 -36 C10 -46 23 -44 24 -34 C26 -18 4 -12 0 -4 Z';

const INK = '#0B1A12';

export type KisaMood = 'smile' | 'oh';

export interface KisaFaceProps {
  /** Width and height in px. */
  size?: number;
  mood?: KisaMood;
  /**
   * Set when the face is the subject (the onboarding hero); it then becomes an
   * image with this name. Unset, it is decoration and hidden from readers.
   */
  label?: string;
  className?: string;
}

export function KisaFace({ size = 40, mood = 'smile', label, className }: KisaFaceProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 96 96"
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
      className={className}
      data-kisa-face=""
    >
      <g transform="translate(48 44) scale(0.82)">
        {[-45, 45, 135, 225].map((angle) => (
          <path
            key={angle}
            transform={`rotate(${angle})`}
            d={LEAF}
            style={{ fill: 'var(--color-kisa, #1FBF6A)' }}
          />
        ))}
      </g>
      <circle cx="48" cy="44" r="15" fill="#5FE39A" />
      <ellipse cx="42.5" cy="42" rx="2.6" ry="3.2" fill={INK} />
      <ellipse cx="53.5" cy="42" rx="2.6" ry="3.2" fill={INK} />
      <circle cx="39" cy="47" r="2.2" fill="#FF9DB0" opacity="0.55" />
      <circle cx="57" cy="47" r="2.2" fill="#FF9DB0" opacity="0.55" />
      {mood === 'oh' ? (
        <ellipse cx="48" cy="50" rx="3.2" ry="3.6" fill={INK} />
      ) : (
        <path
          d="M42 48.5 Q48 54 54 48.5"
          fill="none"
          stroke={INK}
          strokeWidth="2.6"
          strokeLinecap="round"
        />
      )}
      <path
        d="M48 58 Q46 70 50 80"
        fill="none"
        style={{ stroke: 'var(--color-kisa-deep, #159a55)' }}
        strokeWidth="3"
        strokeLinecap="round"
      />
    </svg>
  );
}
