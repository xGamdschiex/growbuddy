<script lang="ts">
	import { t } from '$lib/i18n';
	import { onMount } from 'svelte';
	let tr = $state<any>((k: string) => k);

	onMount(() => t.subscribe(v => tr = v));

	// v1.4.0: Gruppierung nach Use-Case. v1.4.30: farbige Icon-Kacheln (grafischer).
	type Tool = { href: string; icon: string; key: string; descKey: string; color: string; pro?: boolean };
	const groups: { title: string; tools: Tool[] }[] = [
		{
			title: 'Zelt',
			tools: [
				{ href: '/tools/devices', icon: '📡', key: 'tools.devices', descKey: 'tools.devices_desc', color: 'info' },
			],
		},
		{
			title: 'Grows',
			tools: [
				{ href: '/grow/new', icon: '🌱', key: 'home.new_grow', descKey: 'home.start_grow', color: 'green' },
				{ href: '/insights', icon: '📈', key: 'tools.insights', descKey: 'tools.insights_desc', color: 'info' },
			],
		},
		{
			title: 'Rechner',
			tools: [
				{ href: '/calc', icon: '🧪', key: 'tools.calc', descKey: 'tools.calc_desc', color: 'accent' },
				{ href: '/tools/vpd', icon: '🌡️', key: 'tools.vpd', descKey: 'tools.vpd_desc', color: 'info' },
				{ href: '/tools/dli', icon: '☀️', key: 'tools.dli', descKey: 'tools.dli_desc', color: 'warning' },
				{ href: '/tools/dry', icon: '🌿', key: 'tools.dry', descKey: 'tools.dry_desc', color: 'green' },
			],
		},
		{
			title: 'Wissen',
			tools: [
				{ href: '/guide/ipm', icon: '🐛', key: 'tools.ipm', descKey: 'tools.ipm_desc', color: 'danger' },
				{ href: '/guide/training', icon: '✂️', key: 'tools.training', descKey: 'tools.training_desc', color: 'green' },
			],
		},
	];

	// Statische Klassen-Map (Tailwind kann dynamische `bg-gb-${x}` nicht tree-shaken).
	const ICON_TINT: Record<string, string> = {
		green: 'bg-gb-green/15 text-gb-green',
		accent: 'bg-gb-accent/15 text-gb-accent',
		info: 'bg-gb-info/15 text-gb-info',
		warning: 'bg-gb-warning/15 text-gb-warning',
		danger: 'bg-gb-danger/15 text-gb-danger',
	};
</script>

<div class="px-4 pt-6 max-w-lg mx-auto space-y-6 pb-24">
	<div>
		<h1 class="text-xl font-bold">{tr('tools.title')}</h1>
	</div>

	{#each groups as group}
		<div class="space-y-2">
			<h2 class="text-xs font-semibold text-gb-text-muted uppercase tracking-wide px-1">{group.title}</h2>
			<div class="space-y-2 stagger-children">
				{#each group.tools as tool}
					<a href={tool.href} class="flex items-center gap-4 bg-gb-surface rounded-2xl p-4 hover:bg-gb-surface-2 transition-colors">
						<span class="w-11 h-11 rounded-xl flex items-center justify-center text-2xl shrink-0 {ICON_TINT[tool.color] ?? ICON_TINT.green}">{tool.icon}</span>
						<div class="min-w-0 flex-1">
							<p class="font-medium">
								{tr(tool.key)}
								{#if tool.pro}<span class="ml-1.5 text-[10px] bg-gb-accent/20 text-gb-accent px-1.5 py-0.5 rounded-full font-bold">PRO</span>{/if}
							</p>
							<p class="text-sm text-gb-text-muted">{tr(tool.descKey)}</p>
						</div>
						<svg class="w-5 h-5 text-gb-text-muted shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
							<path d="M9 18l6-6-6-6" />
						</svg>
					</a>
				{/each}
			</div>
		</div>
	{/each}
</div>
