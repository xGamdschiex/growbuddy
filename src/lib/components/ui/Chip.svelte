<script lang="ts">
	/**
	 * Chip — kleine Badge/Pille (UI-Rework Phase 0, „Lebendig").
	 * Ton-getönt (soft fill + farbiger Text), Pill-Radius.
	 */
	let {
		tone = 'muted',
		title = '',
		children,
	}: {
		tone?: 'green' | 'warn' | 'purple' | 'info' | 'water' | 'danger' | 'muted';
		title?: string;
		children?: import('svelte').Snippet;
	} = $props();
</script>

<span class="chip tone-{tone}" {title}>{@render children?.()}</span>

<style>
	.chip {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		font-size: 11px;
		font-weight: 500;
		line-height: 1;
		padding: 3px 8px;
		border-radius: var(--r-pill);
		white-space: nowrap;
	}
	.tone-muted {
		background: var(--color-gb-surface-2);
		color: var(--color-gb-text-muted);
	}
	.tone-green {
		background: color-mix(in srgb, var(--color-gb-green) 18%, transparent);
		color: var(--color-gb-green);
	}
	.tone-warn {
		background: color-mix(in srgb, var(--color-gb-warning) 18%, transparent);
		color: var(--color-gb-warning);
	}
	.tone-purple {
		background: color-mix(in srgb, var(--color-gb-accent) 18%, transparent);
		color: var(--color-gb-accent);
	}
	.tone-info {
		background: color-mix(in srgb, var(--color-gb-info) 18%, transparent);
		color: var(--color-gb-info);
	}
	.tone-water {
		background: color-mix(in srgb, var(--color-gb-water) 18%, transparent);
		color: var(--color-gb-water);
	}
	.tone-danger {
		background: color-mix(in srgb, var(--color-gb-danger) 18%, transparent);
		color: var(--color-gb-danger);
	}
</style>
