import { KisaFace } from '@/components/kisa/face';

/**
 * Kisa, the four-leaf clover who leads onboarding: the one shared face
 * (`components/kisa`), under the name the onboarding chat already uses.
 */
export function Kisa({
  size,
  label,
  className,
}: {
  size: number;
  /** Set for the large hero; the small one beside a bubble is decorative. */
  label?: string;
  className?: string;
}) {
  return <KisaFace size={size} label={label} className={className} />;
}
