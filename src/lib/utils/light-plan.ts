/**
 * Lichtplan-Hinweis: passt die Zeitschaltung der Lampe zu Sorte (Auto/Photo) und Phase?
 * Bewusst zurückhaltend – nur eindeutige Fälle (Photo in der Blüte braucht 12/12).
 */

export interface LightPlanHint {
	/** 'warn' = Pflanze blüht so nicht richtig, 'info' = üblicher Wert weicht ab */
	level: 'warn' | 'info';
	key: string;
	/** Vorgeschlagene Lichtdauer in Minuten (Startzeit bleibt) */
	minutes: number;
}

export function lightPlanHint(strainType: 'auto' | 'photo' | undefined, phase: string | null, lightMinutes: number | null): LightPlanHint | null {
	if (!strainType || !phase || lightMinutes === null) return null;
	if (strainType === 'photo') {
		if ((phase === 'Bloom' || phase === 'Flush') && lightMinutes !== 720) return { level: 'warn', key: 'light.photo_bloom', minutes: 720 };
		if ((phase === 'Veg' || phase === 'Clone' || phase === 'Seedling') && lightMinutes <= 780) return { level: 'warn', key: 'light.photo_veg', minutes: 1080 };
		return null;
	}
	// Autos blühen unabhängig vom Licht; 18–20 h sind üblich
	if (lightMinutes < 1080) return { level: 'info', key: 'light.auto_short', minutes: 1080 };
	return null;
}
