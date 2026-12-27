#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <windows.graphics.capture.interop.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <winrt/Windows.Graphics.Capture.h>
#include <winrt/Windows.Graphics.DirectX.Direct3D11.h>
#include <winrt/Windows.Graphics.DirectX.h>
#include <winrt/Windows.Foundation.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <wrl.h>
#include <wrl/implements.h>
#include <fcntl.h>
#include <io.h>
#include <fstream>
#include <filesystem>
#include <thread>
#include <array>
#include <vector>
#include <atomic>
#include <cmath>
#include <string>
#include <cstdio>
#include <iomanip>
using namespace winrt;
namespace wc=winrt::Windows::Graphics::Capture;
namespace dx=winrt::Windows::Graphics::DirectX;
namespace dr=winrt::Windows::Graphics::DirectX::Direct3D11;
namespace fs=std::filesystem;
using namespace Microsoft::WRL;
LONGLONG qpc100(){LARGE_INTEGER v,f; QueryPerformanceCounter(&v);QueryPerformanceFrequency(&f);return (v.QuadPart/f.QuadPart)*10000000 + (v.QuadPart%f.QuadPart)*10000000/f.QuadPart;}
struct Completion: RuntimeClass<RuntimeClassFlags<ClassicCom>,FtmBase,IActivateAudioInterfaceCompletionHandler>{
 HANDLE done=CreateEvent(nullptr,FALSE,FALSE,nullptr);ComPtr<IAudioClient> client;HRESULT hr=E_FAIL;
 ~Completion(){CloseHandle(done);}
 STDMETHOD(ActivateCompleted)(IActivateAudioInterfaceAsyncOperation* op)override{
  ComPtr<IUnknown> obj;HRESULT state=E_FAIL;hr=op->GetActivateResult(&state,obj.GetAddressOf());if(SUCCEEDED(hr))hr=state;if(SUCCEEDED(hr))hr=obj.As(&client);SetEvent(done);return S_OK;
 }
};
struct AT{
 DWORD pid;fs::path dir;std::atomic<bool>ready=false,stop=false;std::atomic<HRESULT>err=S_OK;
 explicit AT(DWORD p,fs::path d):pid(p),dir(d){}
 void run(){try{init_apartment(apartment_type::multi_threaded);
 AUDIOCLIENT_ACTIVATION_PARAMS act{};act.ActivationType=AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;act.ProcessLoopbackParams.TargetProcessId=pid;act.ProcessLoopbackParams.ProcessLoopbackMode=PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE;
 PROPVARIANT args{};args.vt=VT_BLOB;args.blob.cbSize=sizeof(act);args.blob.pBlobData=(BYTE*)&act;
 auto handler=Make<Completion>();ComPtr<IActivateAudioInterfaceAsyncOperation> op;
 check_hresult(ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,__uuidof(IAudioClient),&args,handler.Get(),op.GetAddressOf()));
 if(WaitForSingleObject(handler->done,8000)!=WAIT_OBJECT_0)throw hresult_error(E_ABORT);
 check_hresult(handler->hr);auto ac=handler->client;
 WAVEFORMATEX fmt{};fmt.wFormatTag=WAVE_FORMAT_PCM;fmt.nChannels=2;fmt.nSamplesPerSec=48000;fmt.wBitsPerSample=16;fmt.nBlockAlign=4;fmt.nAvgBytesPerSec=192000;
 check_hresult(ac->Initialize(AUDCLNT_SHAREMODE_SHARED,AUDCLNT_STREAMFLAGS_LOOPBACK|AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,0,0,&fmt,nullptr));
 ComPtr<IAudioCaptureClient> cc;check_hresult(ac->GetService(IID_PPV_ARGS(cc.GetAddressOf())));std::ofstream out(dir/L"process-pcm.s16",std::ios::binary);std::ofstream log(dir/L"audio-packets.csv");log<<"qpc100,device_frame,frames,flags,byte_offset,observed_qpc100\n";std::array<char,16384> zeros{};unsigned long long offset=0;
 check_hresult(ac->Start());ready=true;while(!stop){UINT32 n=0;check_hresult(cc->GetNextPacketSize(&n));while(n){BYTE* dat=nullptr;UINT32 frames=0;DWORD flags=0;UINT64 pos=0,q=0;check_hresult(cc->GetBuffer(&dat,&frames,&flags,&pos,&q));const auto obs=qpc100();const auto bytes=frames*4;
 if(flags&AUDCLNT_BUFFERFLAGS_SILENT){for(UINT32 k=0;k<bytes;){UINT32 sz=(std::min)(bytes-k,(UINT32)zeros.size());out.write(zeros.data(),sz);k+=sz;}}else out.write((char*)dat,bytes);
 log<<q<<","<<pos<<","<<frames<<","<<flags<<","<<offset<<","<<obs<<"\n";offset+=bytes;check_hresult(cc->ReleaseBuffer(frames));check_hresult(cc->GetNextPacketSize(&n));}Sleep(3);}ac->Stop();}catch(hresult_error const&e){err=e.code();std::fwprintf(stderr,L"AUDIO_FAIL 0x%08x %s\n",(unsigned)e.code(),e.message().c_str());}catch(...){err=E_FAIL;}}
};
int wmain(int n,wchar_t** v){if(n!=6){std::fprintf(stderr,"usage: ClockScoped PID HWND duration_s output_dir synthetic_drop_0_or_1\n");return 2;}
 try{init_apartment(apartment_type::multi_threaded);DWORD pid=std::stoul(v[1]);HWND wnd=(HWND)(uintptr_t)std::stoull(v[2]);int secs=std::stoi(v[3]);fs::path out(v[4]);bool drop=std::stoi(v[5])!=0;DWORD owner=0;GetWindowThreadProcessId(wnd,&owner);if(pid!=owner||!IsWindowVisible(wnd)||secs<5||secs>600||!fs::is_directory(out))return 3;
 HANDLE hp=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,pid);if(!hp)return 4;std::wstring img(32768,0);DWORD len=(DWORD)img.size();QueryFullProcessImageNameW(hp,0,img.data(),&len);img.resize(len);
 wchar_t own[MAX_PATH]{};GetModuleFileNameW(nullptr,own,MAX_PATH);
 fs::path expected=fs::path(own).parent_path()/L"ClockBeacon.exe";fs::path unreal=UE_EDITOR_EXE;
 if(_wcsicmp(img.c_str(),expected.c_str()) && _wcsicmp(img.c_str(),unreal.c_str())){std::fprintf(stderr,"scope rejects executable\n");return 5;}
 com_ptr<ID3D11Device> dev;com_ptr<ID3D11DeviceContext> ctx;D3D_FEATURE_LEVEL fl;
 check_hresult(D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,nullptr,0,D3D11_SDK_VERSION,dev.put(),&fl,ctx.put()));
 auto dd=dev.as<IDXGIDevice>();com_ptr<::IInspectable> obj;check_hresult(CreateDirect3D11DeviceFromDXGIDevice(dd.get(),obj.put()));auto wd=obj.as<dr::IDirect3DDevice>();
 auto interop=get_activation_factory<wc::GraphicsCaptureItem,IGraphicsCaptureItemInterop>();wc::GraphicsCaptureItem item{nullptr};
 check_hresult(interop->CreateForWindow(wnd,guid_of<wc::GraphicsCaptureItem>(),put_abi(item)));auto sz=item.Size();
 auto pool=wc::Direct3D11CaptureFramePool::CreateFreeThreaded(wd,dx::DirectXPixelFormat::B8G8R8A8UIntNormalized,3,sz);auto ses=pool.CreateCaptureSession(item);ses.IsCursorCaptureEnabled(false);
 D3D11_TEXTURE2D_DESC td{};td.Width=sz.Width;td.Height=sz.Height;td.MipLevels=1;td.ArraySize=1;td.Format=DXGI_FORMAT_B8G8R8A8_UNORM;td.SampleDesc.Count=1;td.Usage=D3D11_USAGE_STAGING;td.CPUAccessFlags=D3D11_CPU_ACCESS_READ;com_ptr<ID3D11Texture2D> stg;check_hresult(dev->CreateTexture2D(&td,nullptr,stg.put()));std::vector<char> px((size_t)sz.Width*sz.Height*4);
 AT audio(pid,out);std::thread ath([&]{audio.run();});struct finish{AT&a;std::thread&t;~finish(){a.stop=true;t.join();}}guard{audio,ath};
 for(int i=0;i<2000&&!audio.ready&&SUCCEEDED(audio.err);i++)Sleep(5);
 if(!audio.ready){check_hresult(FAILED(audio.err)?audio.err.load():E_ABORT);}
 ses.StartCapture();const auto zero=qpc100();const auto end=zero+secs*10000000LL;_setmode(_fileno(stdout),_O_BINARY);
 std::ofstream pl(out/L"source-video.csv");pl<<"hns,observed_qpc100,emitted,reason\n";std::ofstream manifest(out/L"native-clock.txt");
 manifest<<pid<<" "<<(unsigned long long)wnd<<" "<<sz.Width<<" "<<sz.Height<<" "<<zero<<" "<<end<<"\n";manifest.flush();std::fprintf(stderr,"ARMED window=%llu pid=%u %dx%d QPC=%lld\n",(unsigned long long)wnd,pid,sz.Width,sz.Height,zero);fflush(stderr);
 std::array<LONGLONG,4> hdr={sz.Width,sz.Height,zero,secs};fwrite(hdr.data(),8,4,stdout);fflush(stdout);
 LONGLONG last=-1;bool first=true;while(qpc100()<end&&WaitForSingleObject(hp,0)==WAIT_TIMEOUT){check_hresult(audio.err.load());
 auto frame=pool.TryGetNextFrame();if(!frame){Sleep(2);continue;}auto t=frame.SystemRelativeTime().count();auto recv=qpc100();auto c=frame.ContentSize();if(c.Width!=sz.Width||c.Height!=sz.Height){throw hresult_error(E_INVALIDARG,L"captured window resized");}
 if(t<zero||t<=last||t>=end){pl<<t<<","<<recv<<",0,range\n";continue;}
 auto rel=(t-zero)/10000000.;if(drop&&((rel>=21.25&&rel<22.55)||(rel>=52.0&&rel<53.65)||(rel>=80&&rel<81.2))){pl<<t<<","<<recv<<",0,testdrop\n";continue;}
 if(!first && (t-last)<200000){pl<<t<<","<<recv<<",0,sampling\n";continue;}first=false;last=t;
 auto da=frame.Surface().as<::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess>();com_ptr<ID3D11Texture2D> tex;check_hresult(da->GetInterface(IID_PPV_ARGS(tex.put())));ctx->CopyResource(stg.get(),tex.get());D3D11_MAPPED_SUBRESOURCE m{};check_hresult(ctx->Map(stg.get(),0,D3D11_MAP_READ,0,&m));for(int y=0;y<sz.Height;y++){memcpy(px.data()+(size_t)y*sz.Width*4,(BYTE*)m.pData+(size_t)y*m.RowPitch,sz.Width*4);}ctx->Unmap(stg.get(),0);
 pl<<t<<","<<recv<<",1,frame\n";if(fwrite(&t,8,1,stdout)!=1||fwrite(px.data(),px.size(),1,stdout)!=1)throw hresult_error(E_ABORT,L"capture pipe closed");fflush(stdout);
 }LONGLONG actualEnd=(std::min)(qpc100(),end);LONGLONG signal=-actualEnd;fwrite(&signal,8,1,stdout);fflush(stdout);ses.Close();pool.Close();CloseHandle(hp);return 0;
 }catch(hresult_error const&e){std::fwprintf(stderr,L"VIDEO_FAIL 0x%08x %s\n",(unsigned)e.code(),e.message().c_str());return 6;}catch(...){fprintf(stderr,"unexpected native capture failure\n");return 7;}}