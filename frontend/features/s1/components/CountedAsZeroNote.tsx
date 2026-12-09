/** R-6: a total that adds categories as 0 says so beside the figure. The labels and the flag are the server's. */
export function CountedAsZeroNote({ labels }: { labels?: string[] }) {
  if (!labels) return null;
  return <span className="s1-muted">Includes categories counted as 0: {labels.join(", ")}</span>;
}
