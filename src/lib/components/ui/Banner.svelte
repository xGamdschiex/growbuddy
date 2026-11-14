<script lang="ts">
	/**
	 * Banner — getönte Hinweis-/Alert-Box (UI-Rework Phase 0, „Lebendig").
	 * Soft-Tint + Border nach Ton; Default-Textfarbe = Ton (Inhalt kann via
	 * text-gb-text-muted etc. überschreiben). Inhalt via Slot.
	 */
	let {
		tone = 'info',
		children,
	}: {
		tone?: 'info' | 'water' | 'purple' | 'warn' | 'danger' | 'green';
		children?: import('svelte').Snippet;
	} = $props();
</script>

<div class="banner tone-{tone}">{@render children?.()}</div>

<style>
	.banner {
		border-radius: var(--r-md);
		padding: 10px 12px;
		font-size: 12px;
		line-height: 1.5;
		border: 1px solid;
	}
	.tone-info {
		background: color-mix(in srgb, var(--color-gb-info) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-info) 25%, transparent);
		color: var(--color-gb-info);
	}
	.tone-water {
		background: color-mix(in srgb, var(--color-gb-water) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-water) 25%, transparent);
		color: var(--color-gb-water);
	}
	.tone-purple {
		background: color-mix(in srgb, var(--color-gb-accent) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-accent) 25%, transparent);
		color: var(--color-gb-accent);
	}
	.tone-warn {
		background: color-mix(in srgb, var(--color-gb-warning) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-warning) 25%, transparent);
		color: var(--color-gb-warning);
	}
	.tone-danger {
		background: color-mix(in srgb, var(--color-gb-danger) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-danger) 25%, transparent);
		color: var(--color-gb-danger);
	}
	.tone-green {
		background: color-mix(in srgb, var(--color-gb-green) 10%, transparent);
		border-color: color-mix(in srgb, var(--color-gb-green) 25%, transparent);
		color: var(--color-gb-green);
	}
</style>
