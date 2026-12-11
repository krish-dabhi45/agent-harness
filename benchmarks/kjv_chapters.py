"""Extract whole chapters, verse by verse, from Project Gutenberg eBook #10 (KJV, public domain) for the ADR-0015 Bible run.
Operator data preparation (amendment 2): deterministic, self-checked against verses the operator verified earlier.
Usage: python3 benchmarks/kjv_chapters.py pg10.txt OUT_DIR"""
import hashlib, re, sys
from pathlib import Path

BOOKS = {'Psalms': 'The Book of Psalms', 'Haggai': 'Haggai', 'Malachi': 'Malachi', 'John': 'The Gospel According to Saint John'}
CHAPTERS = [('Psalms', 23), ('Psalms', 80), ('John', 3), ('Haggai', 1), ('Malachi', 2)]
CHECK = {('Psalms', 23, 1): 'The LORD is my shepherd; I shall not want.',
         ('Psalms', 80, 19): 'Turn us again, O LORD God of hosts, cause thy face to shine; and we shall be saved.',
         ('John', 3, 16): 'For God so loved the world, that he gave his only begotten Son, that whosoever believeth in him should not perish, but have everlasting life.',
         ('Malachi', 2, 5): 'My covenant was with him of life and peace; and I gave them to him for the fear wherewith he feared me, and was afraid before my name.'}

def book_text(lines, heading):
    starts = [i for i, l in enumerate(lines) if l.strip() == heading]
    i = starts[-1]  # the last exact heading line is the book itself (the first is the table of contents)
    j = next(k for k in range(i+1, len(lines)) if lines[k].strip() in set(BOOKS.values()) | {'The Gospel According to Saint Matthew', 'The Acts of the Apostles', 'Zechariah', 'The Proverbs'})
    return ' '.join(' '.join(lines[i+1:j]).split())

def verses(text):
    parts = re.split(r'(?:^| )(\d+):(\d+) ', text)
    return {(int(parts[k]), int(parts[k+1])): parts[k+2].strip() for k in range(1, len(parts)-2, 3)}

def main(src, out):
    raw = Path(src).read_bytes(); assert hashlib.sha256(raw).hexdigest().startswith('0204adae'), 'not the reviewed Gutenberg file'
    lines = raw.decode('utf-8-sig').replace('\r', '').split('\n'); out = Path(out); out.mkdir(parents=True, exist_ok=True)
    got = {b: verses(book_text(lines, h)) for b, h in BOOKS.items()}
    for (b, c, v), want in CHECK.items(): assert got[b][(c, v)] == want, (b, c, v, got[b].get((c, v)))
    for b, c in CHAPTERS:
        vs = sorted((v, t) for (ch, v), t in got[b].items() if ch == c)
        assert [v for v, _ in vs] == list(range(1, len(vs)+1)), f'{b} {c}: verses not contiguous'
        (out/f'{b}-{c}.txt').write_text(''.join(f'{v} {t}\n' for v, t in vs), encoding='utf-8')
        print(f'{b} {c}: {len(vs)} verses')
    (out/'SOURCE.txt').write_text(f'King James Version, Project Gutenberg eBook #10 (public domain), https://www.gutenberg.org/cache/epub/10/pg10.txt, file sha256 {hashlib.sha256(raw).hexdigest()}\n')

if __name__ == '__main__': main(*sys.argv[1:3])
