/**
 * Sensor-Tageswerte eines Grows laden (Pi-Bridge, Stundenraster → Tage).
 * Laufender Grow nur, wenn er im Zelt steht; abgeschlossene Grows, falls es im Zeitraum Messwerte gibt.
 */
import { devicesStore, linkedGrowId, type DevicesState } from '$lib/stores/devices';
import type { Grow } from '$lib/stores/grow';
import { sensorDays, type SensorDay } from '$lib/utils/climate-days';

export function sensorRelevant(dev: DevicesState, activeGrowIds: string[], grow: Grow | undefined | null): boolean {
	if (!grow || dev.gate !== 'ok' || !dev.bridge) return false;
	return grow.status !== 'active' || linkedGrowId(dev, activeGrowIds) === grow.id;
}

export async function loadSensorDays(grow: Grow): Promise<SensorDay[]> {
	const fromS = Math.floor(new Date(grow.started_at).getTime() / 1000);
	const toS = Math.floor((grow.harvested_at ? new Date(grow.harvested_at).getTime() : Date.now()) / 1000);
	const points = await devicesStore.hourly(fromS, toS);
	return points ? sensorDays(points, 3600) : [];
}
