// The self-hosted sprite contains just the Lucide symbols used by the dashboard.
function uiIcon(name, size = 16) {
  if (!/^[a-z][a-z0-9-]*$/.test(name) || ![16, 20, 24].includes(size)) throw new TypeError("Unknown icon or size");
  return '<svg class="ui-icon" width="' + size + '" height="' + size +
    '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"' +
    ' aria-hidden="true" focusable="false"><use href="/icons/lucide.svg#' + name + '"></use></svg>';
}

// Initial static controls use the same component as the JavaScript views.
if (typeof document !== "undefined" && document.querySelectorAll) {
  for (const marker of document.querySelectorAll("[data-ui-icon]")) {
    marker.outerHTML = uiIcon(marker.dataset.uiIcon, Number(marker.dataset.iconSize || 16));
  }
}
