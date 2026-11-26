"""Preserve every existing icon frame, using Windows/GDI-compatible DIB entries."""
from pathlib import Path
from PIL import Image

def normalize(path):
    path=Path(path)
    with Image.open(path) as icon:
        sizes=sorted(icon.ico.sizes())
        frames=[icon.ico.getimage(size).convert('RGBA') for size in sizes]
        temporary=path.with_suffix('.new.ico')
        frames[-1].save(temporary,format='ICO',bitmap_format='bmp',sizes=sizes,append_images=frames[:-1])
    with Image.open(temporary) as result:
        assert all(result.ico.getimage(frame.size).convert('RGBA').tobytes()==frame.tobytes() for frame in frames)
    temporary.replace(path)

if __name__=='__main__':
    normalize(Path(__file__).resolve().parents[1]/'voxen.ico')
