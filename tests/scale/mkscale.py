import os, sys, random, io
from PIL import Image
root, nfiles, nphotos = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
random.seed(7)
words = "invoice report budget plan meeting notes holiday family music project draft final contract summary letter".split()
for i in range(nfiles):
    d = os.path.join(root, "docs", f"y{2015 + i % 10}", f"m{i % 12:02d}", f"batch{i // 1000:03d}")
    os.makedirs(d, exist_ok=True)
    name = f"{random.choice(words)}-{i:06d}.txt"
    with open(os.path.join(d, name), "w") as f:
        f.write(" ".join(random.choice(words) for _ in range(40)) + f" unique{i}\n")
for i in range(nphotos):
    d = os.path.join(root, "Photos", f"{2016 + i % 9}", f"{i % 12 + 1:02d}")
    os.makedirs(d, exist_ok=True)
    img = Image.new("RGB", (800, 600), tuple(random.randint(0, 255) for _ in range(3)))
    ex = Image.Exif(); ex[271], ex[272] = "Canon", "EOS"
    ex.get_ifd(0x8769)[36867] = f"{2016 + i % 9}:{i % 12 + 1:02d}:{i % 28 + 1:02d} 12:{i % 60:02d}:00"
    img.save(os.path.join(d, f"IMG_{i:05d}.jpg"), "JPEG", quality=60, exif=ex)
# one folder with many files (File Station listing)
d = os.path.join(root, "big-folder"); os.makedirs(d, exist_ok=True)
for i in range(10000):
    open(os.path.join(d, f"file-{i:05d}.dat"), "w").write("x")
