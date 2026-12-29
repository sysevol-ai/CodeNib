#include <cuda_runtime.h>

// A 3x3 blur weighted by each texel's alpha, one thread per pixel.
__global__ void blur(const float4 *src, float4 *dst, int width, int height)
{
    int x = blockIdx.x * blockDim.x + threadIdx.x;
    int y = blockIdx.y * blockDim.y + threadIdx.y;
    if (x < 1 || y < 1 || x >= width - 1 || y >= height - 1) return;

    float4 sum = make_float4(0, 0, 0, 0);
    float total = 0;
    for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
            const float4 *texel = &src[(y + dy) * width + (x + dx)];
            float4 colour = *texel;
            float weight = texel->w;
            sum.x += colour.x * weight;
            sum.y += colour.y * weight;
            sum.z += colour.z * weight;
            sum.w += colour.w * weight;
            total += weight;
        }
    }
    float by = 1.0f / fmaxf(total, 1e-6f);
    dst[y * width + x] = make_float4(sum.x * by, sum.y * by, sum.z * by, sum.w * by);
}
