#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <mmsystem.h>
#include <filesystem>
#include <fstream>
#include <vector>
#include <cmath>
#include <string>
#include <cstdio>
#include <algorithm>
namespace fs=std::filesystem;
const int W=384,H=180,RATE=48000;
const double beats[]={4,17,23.0,37,51,54.1,70,81.7,91,96};
LONGLONG qpc100(){LARGE_INTEGER v,f;QueryPerformanceCounter(&v);QueryPerformanceFrequency(&f);return (v.QuadPart/f.QuadPart)*10000000+(v.QuadPart%f.QuadPart)*10000000/f.QuadPart;}
fs::path dir;HWAVEOUT wave=nullptr;WAVEHDR wavehdr{};std::vector<short> data;std::ofstream marks;bool armed=false;DWORD sample=0;int prev=-2;LONGLONG lastpaint=0;bool active(double s){for(auto x:beats)if(s>=x&&s<x+.30)return true;return false;}
void rect(HDC dc,int x,int y,int w,int h,COLORREF color){RECT rr={x,y,x+w,y+h};HBRUSH b=CreateSolidBrush(color);FillRect(dc,&rr,b);DeleteObject(b);}
void begin(){WAVEFORMATEX f{};f.wFormatTag=WAVE_FORMAT_PCM;f.nChannels=2;f.nSamplesPerSec=RATE;f.wBitsPerSample=16;f.nBlockAlign=4;f.nAvgBytesPerSec=RATE*4;auto hr=waveOutOpen(&wave,WAVE_MAPPER,&f,0,0,CALLBACK_NULL);if(hr){std::fprintf(stderr,"waveOutOpen %u\n",hr);PostQuitMessage(3);return;}data.resize(100*RATE*2);for(double x:beats){int j=(int)std::llround(x*RATE);for(int k=0;k<(int)(.30*RATE);k++){double ramp=(std::min)(1.,(std::min)(k/120.,(.30*RATE-k)/120.));auto a=(short)(8500*ramp*std::sin(2*3.14159265358979*970.*k/RATE));data[2*(j+k)]=a;data[2*(j+k)+1]=a;}}wavehdr.lpData=(LPSTR)data.data();wavehdr.dwBufferLength=(DWORD)data.size()*2;
 if(waveOutPrepareHeader(wave,&wavehdr,sizeof(wavehdr))||waveOutWrite(wave,&wavehdr,sizeof(wavehdr))){PostQuitMessage(5);return;}armed=true;std::ofstream(dir/L"beacon-start-qpc.txt")<<qpc100()<<"\n";}
LRESULT CALLBACK proc(HWND h,UINT m,WPARAM wp,LPARAM lp){switch(m){
case WM_TIMER:{if(!armed&&fs::exists(dir/L"go"))begin();if(armed){MMTIME tm{};tm.wType=TIME_SAMPLES;if(waveOutGetPosition(wave,&tm,sizeof(tm))!=MMSYSERR_NOERROR||tm.wType!=TIME_SAMPLES){PostQuitMessage(6);return 0;}sample=tm.u.sample;}double s=sample/(double)RATE;LONGLONG now=qpc100();LONGLONG repaint=(s>=25&&s<29||s>=73&&s<77)?1600000:280000;if(now-lastpaint>=repaint){lastpaint=now;InvalidateRect(h,nullptr,FALSE);UpdateWindow(h);} if(fs::exists(dir/L"end")||s>99.9)PostQuitMessage(0);return 0;}
case WM_PAINT:{PAINTSTRUCT ps;HDC dc=BeginPaint(h,&ps);HDC mem=CreateCompatibleDC(dc);HBITMAP bm=CreateCompatibleBitmap(dc,W,H);auto old=SelectObject(mem,bm);rect(mem,0,0,W,H,RGB(17,22,29));rect(mem,8,7,368,9,RGB(54,180,132));double secs=sample/(double)RATE;int code=armed?(int)std::floor(secs*20):0;
 for(int i=0;i<12;i++)rect(mem,10+25*i,30,21,30,((code>>i)&1)?RGB(248,248,248):RGB(30,39,47));
 bool lit=armed&&active(secs);rect(mem,12,82,118,74,lit?RGB(250,148,25):RGB(45,40,40));SetBkMode(mem,TRANSPARENT);SetTextColor(mem,RGB(238,240,242));wchar_t txt[75];swprintf_s(txt,L"LOCAL SYNC   %07.3f",secs);TextOutW(mem,143,95,txt,(int)wcslen(txt));TextOutW(mem,143,123,L"synthetic clock / pulse",23);
 BitBlt(dc,0,0,W,H,mem,0,0,SRCCOPY);SelectObject(mem,old);DeleteObject(bm);DeleteDC(mem);EndPaint(h,&ps);if(armed){marks<<qpc100()<<","<<sample<<","<<code<<","<<lit<<"\n";if(lit!=prev){marks.flush();prev=lit;}}return 0;}
case WM_CLOSE:DestroyWindow(h);return 0;case WM_DESTROY:PostQuitMessage(0);return 0;}return DefWindowProcW(h,m,wp,lp);}
int wmain(int argc,wchar_t**argv){if(argc!=2)return 2;dir=argv[1];if(!fs::is_directory(dir))return 2;SetProcessDPIAware();WNDCLASSW wc{};wc.lpfnWndProc=proc;wc.hInstance=GetModuleHandleW(nullptr);wc.lpszClassName=L"ScopeClockSyntheticOnly";RegisterClassW(&wc);HWND h=CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE,wc.lpszClassName,L"Local synthetic AV validation",WS_POPUP,120,120,W,H,nullptr,nullptr,wc.hInstance,nullptr);if(!h)return 1;ShowWindow(h,SW_SHOWNOACTIVATE);UpdateWindow(h);marks.open(dir/L"beacon-render.csv");marks<<"actual_paint_qpc100,actual_wave_samples,pixel_50ms_code,flash\n";std::ofstream(dir/L"beacon-window.txt")<<GetCurrentProcessId()<<" "<<(unsigned long long)h<<"\n";SetTimer(h,1,10,nullptr);MSG msg;while(GetMessageW(&msg,nullptr,0,0)>0){TranslateMessage(&msg);DispatchMessageW(&msg);}if(wave){waveOutReset(wave);waveOutUnprepareHeader(wave,&wavehdr,sizeof(wavehdr));waveOutClose(wave);}return(int)msg.wParam;}