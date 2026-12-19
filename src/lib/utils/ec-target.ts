/**
 * EC-Soll vs. gemessene EC (v1.7.9).
 *
 * Bis v1.7.8 hat „Als Check-in anlegen“ im Rechner den EC-SOLLWERT in `ec_measured` geschrieben.
 * Damit landete die Rechner-EC als „gemessen“ in Statistik, Check-in-Vorbelegung und Pi-Display.
 * Seitdem: Sollwert in `ec_target`, `ec_measured` nur noch für echte Messungen.
 *
 * Altdaten: Check-ins aus dem Rechner erkennt man an der Notiz „… EC-Soll: <Wert> <Einheit> …“.
 * Nur wenn `ec_measured` (fast) genau diesem Sollwert entspricht, wird er nach `ec_target` verschoben –
 * hat jemand später von Hand einen echten Messwert eingetragen, bleibt der unangetastet.
 */
import { toMsPerCm, type ECEinheit } from '$lib/calc/units';

const UNITS: ECEinheit[] = ['mS/cm', 'µS/cm', 'ppm500', 'ppm700'];

/** EC-Soll aus der Rechner-Notiz (mS/cm), sonst null. */
export function ecTargetFromNotes(notes: string | null | undefined): number | null {
	if (!notes) return null;
	const m = /EC-Soll:\s*([\d.,]+)\s*(mS\/cm|µS\/cm|ppm500|ppm700)/.exec(notes);
	if (!m) return null;
	const v = Number(m[1].replace(',', '.'));
	const unit = m[2] as ECEinheit;
	if (!Number.isFinite(v) || v <= 0 || !UNITS.includes(unit)) return null;
	return toMsPerCm(v, unit);
}

/** Migration eines Check-ins: Rechner-Soll aus ec_measured nach ec_target. Unverändert, wenn nicht zutreffend. */
export function migrateCalcEc<T extends { notes?: string | null; ec_measured?: number | null; ec_target?: number | null }>(c: T): T {
	if (c.ec_target != null || c.ec_measured == null) return c;
	const soll = ecTargetFromNotes(c.notes);
	if (soll === null) return c;
	if (Math.abs(c.ec_measured - soll) > Math.max(0.02, soll * 0.02)) return c; // echter Messwert → bleibt
	return { ...c, ec_measured: null, ec_target: soll };
}
