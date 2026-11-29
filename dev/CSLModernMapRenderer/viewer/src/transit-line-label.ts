// Line capsules from AFObject's offline map; preserve the exported colour in both skins.
export function lineLabel(name: string, color?: string): HTMLSpanElement {
  const label = document.createElement('span');
  label.className = 'navigation-line-badge'; label.textContent = name;
  if (color && /^#[\da-f]{6}$/i.test(color)) {
    const [r, g, b] = [1, 3, 5].map(index => {
      const channel = parseInt(color.slice(index, index + 2), 16) / 255;
      return channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    });
    label.style.backgroundColor = color;
    label.style.color = .2126 * r + .7152 * g + .0722 * b > .179 ? '#000' : '#fff';
  }
  return label;
}
