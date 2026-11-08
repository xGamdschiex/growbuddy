/**
 * AutoPot Athena v3 - EC Unit Conversion
 * Bidirectional conversion between mS/cm, ppm500, ppm700
 */

export type ECEinheit = 'mS/cm' | 'µS/cm' | 'ppm500' | 'ppm700';

/** Multiplication factor to convert FROM mS/cm TO the given unit */
const UNIT_FACTORS: Record<ECEinheit, number> = {
  'mS/cm': 1,
  'µS/cm': 1000,
  'ppm500': 500,
  'ppm700': 700,
};

export const EC_EINHEITEN: ECEinheit[] = ['mS/cm', 'µS/cm', 'ppm500', 'ppm700'];

/** Convert an EC value from mS/cm to the target unit */
export function fromMsPerCm(ec_ms: number, target: ECEinheit): number {
  return ec_ms * UNIT_FACTORS[target];
}

/** Convert an EC value from a source unit to mS/cm */
export function toMsPerCm(ec_value: number, source: ECEinheit): number {
  return ec_value / UNIT_FACTORS[source];
}

/** Convert between any two units */
export function convertEC(value: number, from: ECEinheit, to: ECEinheit): number {
  const ms = toMsPerCm(value, from);
  return fromMsPerCm(ms, to);
}

/** Get the display factor for a unit (for sheet compatibility) */
export function unitFactor(unit: ECEinheit): number {
  return UNIT_FACTORS[unit];
}

/** Format EC value with unit label */
export function formatEC(value: number, unit: ECEinheit): string {
  if (unit === 'mS/cm') {
    return `${round(value, 2)} mS/cm`;
  }
  return `${Math.round(value)} ${unit}`;
}

/** Vernünftiger Step für Number-Inputs in der gegebenen Einheit */
export function ecStep(unit: ECEinheit): number {
  switch (unit) {
    case 'mS/cm': return 0.1;
    case 'µS/cm': return 50;
    case 'ppm500': return 10;
    case 'ppm700': return 10;
  }
}

/** Placeholder/Default in der gegebenen Einheit (≈ 1.5 mS/cm Referenz) */
export function ecPlaceholder(unit: ECEinheit): string {
  switch (unit) {
    case 'mS/cm': return '1.5';
    case 'µS/cm': return '1500';
    case 'ppm500': return '750';
    case 'ppm700': return '1050';
  }
}

function round(n: number, decimals: number): number {
  const f = Math.pow(10, decimals);
  return Math.round(n * f) / f;
}
