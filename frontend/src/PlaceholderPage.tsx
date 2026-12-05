interface Props {
  title: string;
}

export default function PlaceholderPage({ title }: Props) {
  return (
    <section className="glass-panel" style={{ padding: '1.4rem' }}>
      <div className="page-head">
        <h2>{title}</h2>
      </div>
      <div className="empty">该页面尚未设计内容，账户配置位于顶栏。</div>
    </section>
  );
}
