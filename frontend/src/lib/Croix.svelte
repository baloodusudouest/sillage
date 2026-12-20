<script>
  // 0.12.2 : la croix de fermeture commune (même place, même dessin partout) ; voir .croix dans app.css.
  // 0.31 : c'est un Button du socle (variante « outline », taille « icon ») ; la place et le fond sombre viennent de .croix.
  import X from '@lucide/svelte/icons/x'
  import { Button } from '$lib/components/ui/button/index.js'
  let { label, onclick } = $props()
</script>

<Button variant="outline" size="icon" class="croix" aria-label={label} {onclick}><X aria-hidden="true" /></Button>
