<script lang="ts">
	/**
	 * CountUp — animiert eine Zahl auf `value` hoch (Svelte-5 Tween-Klasse, runes-nativ).
	 * Respektiert prefers-reduced-motion (zeigt dann sofort den Zielwert).
	 */
	import { Tween } from 'svelte/motion';
	import { cubicOut } from 'svelte/easing';

	interface Props {
		value: number;
		decimals?: number;
		duration?: number;
	}
	let { value, decimals = 0, duration = 650 }: Props = $props();

	const reduce =
		typeof window !== 'undefined' &&
		!!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

	const tween = new Tween(0);
	$effect(() => {
		tween.set(value, { duration: reduce ? 0 : duration, easing: cubicOut });
	});
</script>

{tween.current.toFixed(decimals)}
