<script lang="ts">
	/**
	 * StatTile — grafische Kennzahl-Kachel (UI-Rework Phase 0, „Lebendig").
	 * Verlaufs-Tint nach Ton + farbiger Glow + animierter CountUp-Wert.
	 */
	import CountUp from '../CountUp.svelte';

	let {
		emoji,
		value,
		label,
		sub = '',
		tone = 'green',
		emojiClass = '',
		glow = true,
	}: {
		emoji: string;
		value: number;
		label: string;
		sub?: string;
		tone?: 'green' | 'purple' | 'warn' | 'water';
		emojiClass?: string;
		glow?: boolean;
	} = $props();
</script>

<div class="st tone-{tone} {glow ? 'glow' : ''}">
	<div class="em {emojiClass}" aria-hidden="true">{emoji}</div>
	<p class="val"><CountUp {value} /></p>
	<p class="lbl">{label}</p>
	{#if sub}<p class="sub">{sub}</p>{/if}
</div>

<style>
	.st {
		position: relative;
		text-align: center;
		border-radius: var(--r-lg);
		border: 1px solid var(--color-gb-border);
		padding: 13px 8px 11px;
		background: var(--color-gb-surface);
		overflow: hidden;
	}
	.st::before {
		content: '';
		position: absolute;
		inset: 0;
		opacity: 0.13;
		background: var(--_grad);
		pointer-events: none;
	}
	.em,
	.val,
	.lbl,
	.sub {
		position: relative;
	}
	.em {
		font-size: 17px;
		line-height: 1;
	}
	.val {
		font-size: 26px;
		font-weight: 800;
		line-height: 1.1;
		margin-top: 4px;
		letter-spacing: -0.02em;
		color: var(--_c);
	}
	.lbl {
		font-size: 11px;
		color: var(--color-gb-text-muted);
		margin-top: 3px;
	}
	.sub {
		font-size: 10px;
		color: var(--color-gb-text-dim);
		margin-top: 1px;
		min-height: 12px;
	}
	.st.glow {
		box-shadow: var(--_glow);
	}
	.tone-green {
		--_c: var(--color-gb-green);
		--_grad: var(--grad-green);
		--_glow: var(--glow-green);
	}
	.tone-purple {
		--_c: var(--color-gb-accent);
		--_grad: linear-gradient(155deg, #a855f7, #d8b4fe);
		--_glow: var(--glow-purple);
	}
	.tone-warn {
		--_c: var(--color-gb-warning);
		--_grad: linear-gradient(155deg, #f59e0b, #fbbf24);
		--_glow: var(--glow-warn);
	}
	.tone-water {
		--_c: var(--color-gb-water);
		--_grad: linear-gradient(155deg, #0ea5e9, #38bdf8);
		--_glow: var(--glow-water);
	}
</style>
