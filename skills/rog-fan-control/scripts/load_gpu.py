# GPU load for fan benchmarks: fp16 matmul loop for D seconds, prints iterations. Uses an existing torch venv (no installs).
import sys, time, torch
D = float(sys.argv[1]); n = 4096
a = torch.randn(n, n, device="cuda", dtype=torch.half); b = torch.randn(n, n, device="cuda", dtype=torch.half)
t0 = time.time(); it = 0
while time.time() - t0 < D:
    for _ in range(20): c = a @ b
    torch.cuda.synchronize(); it += 20
print(f"gpu_iters={it} gpu_ips={it/(time.time()-t0):.1f}")
