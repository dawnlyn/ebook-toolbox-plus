import { authorNames, formatSize } from './api';
import type { Book } from './api';

interface CoverTileProps {
  book: Book;
  size?: 'sm' | 'md' | 'lg';
  showMeta?: boolean;
  selected?: boolean;
  onToggle?: (next: boolean) => void;
  onOpen?: () => void;
  onAuthor?: (name: string) => void;
  downloaded?: boolean;
  local?: boolean;
}

export default function CoverTile({
  book,
  size = 'md',
  showMeta = true,
  selected = false,
  onToggle,
  onOpen,
  onAuthor,
  downloaded = false,
  local = false,
}: CoverTileProps) {
  const name = String(book.name ?? book.title ?? '(无标题)');
  const authors = authorNames(book);
  const meta = formatSize(book.extension ? String(book.extension) : '', book.size ? String(book.size) : '');
  const language = book.language ? String(book.language) : '';

  return (
    <div className={`cover-card ${size}`}>
      <div
        className={downloaded ? 'cover-frame known' : 'cover-frame'}
        onClick={onOpen}
        role={onOpen ? 'button' : undefined}
        tabIndex={onOpen ? 0 : undefined}
        onKeyDown={(event) => {
          if (onOpen && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault();
            onOpen();
          }
        }}
      >
        {book.cover ? (
          <img src={String(book.cover)} alt="" loading="lazy" />
        ) : (
          <div className="cover-blank">无封面</div>
        )}
        {onToggle ? (
          <input
            className="cover-check"
            type="checkbox"
            checked={selected}
            onClick={(event) => event.stopPropagation()}
            onChange={(event) => onToggle(event.target.checked)}
            aria-label={`选择 ${name}`}
          />
        ) : null}
        {downloaded ? <span className="cover-flag">已下载</span> : null}
        {local ? <span className="cover-local">已本地下载</span> : null}
      </div>

      {showMeta ? (
        <>
          <div className="cover-name" onClick={onOpen} title={name}>
            {name}
          </div>
          <div className="cover-sub" title={authors.join(' / ')}>
            {authors.length ? (
              authors.map((author) => (
                <span key={author}>
                  <button type="button" className="link" onClick={() => onAuthor?.(author)}>
                    {author}
                  </button>
                  {' '}
                </span>
              ))
            ) : (
              '作者未知'
            )}
          </div>
          <div className="cover-sub" title={meta}>
            {meta || '—'}
          </div>
          <div className="cover-sub" title={language}>
            {language || '—'}
          </div>
        </>
      ) : null}
    </div>
  );
}
