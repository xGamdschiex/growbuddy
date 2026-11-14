<script lang="ts">
	/**
	 * Card — Flächen-Primitive (UI-Rework Phase 0, „Lebendig").
	 * Optional als Link (href), mit Ton-Tint + Glow. Inhalt via Slot.
	 */
	let {
		href = '',
		tone = '',
		glow = false,
		interactive = true,
		pad = 'md',
		children,
	}: {
		href?: string;
		tone?: '' | 'green' | 'purple' | 'warn' | 'water';
		glow?: boolean;
		interactive?: boolean;
		pad?: 'sm' | 'md' | 'lg';
		children?: import('svelte').Snippet;
	} = $props();

	let cls = $derived(
		`card tone-${tone || 'plain'} pad-${pad} ${glow ? 'glow' : ''} ${interactive && href ? 'ia' : ''}`,
	);
</script>

{#if href}
	<a {href} class={cls}>{@render children?.()}</a>
{:else}
	<div class={cls}>{@render children?.()}</div>
{/if}

<style>
	.card {
		display: block;
		border-radius: var(--r-lg);
		border: 1px solid var(--color-gb-border);
		background: var(--color-gb-surface);
		position: relative;
		overflow: hidden;
		text-decoration: none;
		color: inherit;
		transition:
			background 0.15s ease,
			transform 0.06s ease;
	}
	.pad-sm {
		padding: 12px 14px;
	}
	.pad-md {
		padding: 15px;
	}
	.pad-lg {
		padding: 20px;
	}
	.ia:active {
		transform: scale(0.985);
	}
	.ia.tone-plain:hover {
		background: var(--color-gb-surface-2);
	}
	.tone-green {
		border-color: color-mix(in srgb, var(--color-gb-green) 28%, transparent);
		background: var(--grad-green-soft);
	}
	.tone-warn {
		border-color: color-mix(in srgb, var(--color-gb-warning) 35%, transparent);
		background: linear-gradient(160deg, color-mix(in srgb, #f59e0b 12%, var(--color-gb-surface)), var(--color-gb-surface) 72%);
	}
	.tone-purple {
		border-color: color-mix(in srgb, var(--color-gb-accent) 30%, transparent);
		background: linear-gradient(160deg, color-mix(in srgb, #a855f7 12%, var(--color-gb-surface)), var(--color-gb-surface) 72%);
	}
	.tone-water {
		border-color: color-mix(in srgb, var(--color-gb-water) 28%, transparent);
		background: linear-gradient(160deg, color-mix(in srgb, #0ea5e9 10%, var(--color-gb-surface)), var(--color-gb-surface) 72%);
	}
	.glow.tone-green {
		box-shadow: var(--glow-green);
	}
	.glow.tone-warn {
		box-shadow: var(--glow-warn);
	}
	.glow.tone-purple {
		box-shadow: var(--glow-purple);
	}
	.glow.tone-water {
		box-shadow: var(--glow-water);
	}
	.glow.tone-plain {
		box-shadow: var(--glow-green);
	}
</style>
