#include <metal_stdlib>
using namespace metal;

// A 3x3 blur weighted by each texel's alpha, one thread per pixel.
kernel void blur(texture2d<float, access::read> src,
                 texture2d<float, access::write> dst,
                 uint2 at [[thread_position_in_grid]])
{
    float4 sum = float4(0.0);
    float total = 0.0;
    for (int dy = -1; dy <= 1; dy++) {
        for (int dx = -1; dx <= 1; dx++) {
            uint2 p = uint2(int2(at) + int2(dx, dy));
            float4 colour = src.read(p);
            float weight = src.read(p).a;
            sum += colour * weight;
            total += weight;
        }
    }
    dst.write(sum / max(total, 1e-6), at);
}
