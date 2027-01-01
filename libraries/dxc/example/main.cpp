#ifdef _WIN32
#include <windows.h>
#endif
#include <cstring>
#include <dxc/dxcapi.h>

#include "dxil.h"
#include "spirv.h"

const char source[] = "float4 main(float4 color : COLOR) : SV_Target { return color * 0.5; }";

// Whether the library compiles the shader with these arguments to something that begins with `magic`.
bool compiles(IDxcCompiler3* compiler, LPCWSTR* arguments, UINT32 count, const char* magic) {
    const DxcBuffer text = {source, sizeof source - 1, DXC_CP_UTF8};
    IDxcResult* result = nullptr;
    if (FAILED(compiler->Compile(&text, arguments, count, nullptr, IID_PPV_ARGS(&result)))) return false;
    HRESULT status = E_FAIL;
    IDxcBlob* shader = nullptr;
    const bool good = SUCCEEDED(result->GetStatus(&status)) && SUCCEEDED(status) &&
                      SUCCEEDED(result->GetResult(&shader)) && shader->GetBufferSize() > 4 &&
                      std::memcmp(shader->GetBufferPointer(), magic, 4) == 0;
    if (shader) shader->Release();
    result->Release();
    return good;
}

int main() {
    const char* const direct3d = "DXBC";
    const char* const vulkan = "\x03\x02\x23\x07";
    if (std::memcmp(dxil, direct3d, 4) != 0) return 1;
    if (std::memcmp(spirv, vulkan, 4) != 0) return 2;

    IDxcCompiler3* compiler = nullptr;
    if (FAILED(DxcCreateInstance(CLSID_DxcCompiler, IID_PPV_ARGS(&compiler)))) return 3;
    LPCWSTR arguments[] = {L"-T", L"ps_6_0", L"-E", L"main", L"-spirv"};
    if (!compiles(compiler, arguments, 4, direct3d)) return 4;
    if (!compiles(compiler, arguments, 5, vulkan)) return 5;

    IDxcVersionInfo* info = nullptr;
    if (FAILED(compiler->QueryInterface(IID_PPV_ARGS(&info)))) return 6;
    UINT32 major = 0, minor = 0;
    const bool known = SUCCEEDED(info->GetVersion(&major, &minor));
    info->Release();
    compiler->Release();
    return known && major == 1 ? 0 : 7;
}
