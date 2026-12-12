#define NOMINMAX
#include <windows.h>
#include <commctrl.h>
#include <gdiplus.h>
#include <objidl.h>
#include <windowsx.h>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
#include <thread>
#include <atomic>
#include <mutex>
#include <sstream>
#include <algorithm>
#include <cstdint>
#include <memory>

#pragma comment(lib, "gdiplus.lib")
#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "ole32.lib")

using namespace Gdiplus;

static constexpr UINT WM_FRAME_READY = WM_APP + 1;
static constexpr UINT WM_STATUS_TEXT = WM_APP + 2;
static constexpr int ID_DEVICE = 1001, ID_REFRESH = 1002, ID_START = 1003, ID_STOP = 1004;
static constexpr int ID_BACK = 1005, ID_HOME = 1006, ID_RECENTS = 1007;
static constexpr int ID_MODE = 1008, ID_EDGE = 1009, ID_SIZE = 1010;
static constexpr int ID_CROP_L = 1011, ID_CROP_R = 1012, ID_CROP_T = 1013, ID_CROP_B = 1014;

struct DeviceInfo { std::wstring serial; std::wstring state; };
struct FrameData { HBITMAP bitmap = nullptr; int width = 0; int height = 0; };
struct Transform {
    double sx = 0, sy = 0, sw = 0, sh = 0;
    double dx = 0, dy = 0, dw = 0, dh = 0;
    bool valid = false;
};

static HWND gWindow = nullptr;
static HWND gDeviceBox = nullptr, gStatus = nullptr, gModeBox = nullptr, gEdgeBox = nullptr, gSizeSlider = nullptr;
static HWND gCropL = nullptr, gCropR = nullptr, gCropT = nullptr, gCropB = nullptr;
static std::wstring gAdbPath;
static std::vector<DeviceInfo> gDevices;
static HBITMAP gFrameBitmap = nullptr;
static int gFrameWidth = 0, gFrameHeight = 0;
static Transform gTransform;
static std::atomic<bool> gStopStream{true};
static std::thread gStreamThread;
static std::mutex gProcessMutex;
static HANDLE gStreamProcess = nullptr;
static POINT gMouseDown{};
static DWORD gMouseDownTime = 0;
static bool gMousePressed = false;
static ULONG_PTR gGdiToken = 0;

static std::wstring ExeDirectory() {
    wchar_t path[MAX_PATH]{};
    GetModuleFileNameW(nullptr, path, MAX_PATH);
    std::wstring full(path);
    const auto pos = full.find_last_of(L"\\/");
    return pos == std::wstring::npos ? L"." : full.substr(0, pos);
}
static std::wstring Quote(const std::wstring& s) {
    std::wstring out = L"\"";
    for (wchar_t c : s) {
        if (c == L'"') out += L'\\';
        out += c;
    }
    out += L'"';
    return out;
}
static std::wstring BuildCommand(const std::vector<std::wstring>& args) {
    std::wstring cmd;
    for (const auto& a : args) {
        if (!cmd.empty()) cmd += L' ';
        cmd += Quote(a);
    }
    return cmd;
}
static bool RunCapture(const std::vector<std::wstring>& args, std::string& output, DWORD timeout = 8000) {
    SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
    HANDLE readPipe = nullptr, writePipe = nullptr;
    if (!CreatePipe(&readPipe, &writePipe, &sa, 0)) return false;
    SetHandleInformation(readPipe, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdOutput = writePipe;
    si.hStdError = writePipe;
    HANDLE nullInput = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    si.hStdInput = nullInput;
    PROCESS_INFORMATION pi{};
    std::wstring command = BuildCommand(args);
    const BOOL created = CreateProcessW(nullptr, command.data(), nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW, nullptr, ExeDirectory().c_str(), &si, &pi);
    CloseHandle(writePipe);
    if (nullInput != INVALID_HANDLE_VALUE) CloseHandle(nullInput);
    if (!created) { CloseHandle(readPipe); return false; }

    output.clear();
    char buffer[8192];
    DWORD readCount = 0;
    while (ReadFile(readPipe, buffer, sizeof(buffer), &readCount, nullptr) && readCount) {
        output.append(buffer, buffer + readCount);
        if (output.size() > 2 * 1024 * 1024) break;
    }
    CloseHandle(readPipe);
    WaitForSingleObject(pi.hProcess, timeout);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return code == 0;
}
static void SetStatus(const std::wstring& text) {
    if (gWindow) {
        auto* copy = new std::wstring(text);
        if (!PostMessageW(gWindow, WM_STATUS_TEXT, 0, reinterpret_cast<LPARAM>(copy)))
            delete copy;
    }
}
static void RunAdbAsync(std::wstring serial, std::vector<std::wstring> tail) {
    const std::wstring adb = gAdbPath;
    std::thread([adb, serial, tail]() {
        std::vector<std::wstring> args{adb, L"-s", serial, L"shell"};
        args.insert(args.end(), tail.begin(), tail.end());
        std::string ignored;
        RunCapture(args, ignored, 5000);
    }).detach();
}
static bool ReadExact(HANDLE pipe, BYTE* dst, DWORD count, const std::atomic<bool>& stop) {
    DWORD total = 0;
    while (total < count && !stop.load()) {
        DWORD got = 0;
        if (!ReadFile(pipe, dst + total, count - total, &got, nullptr) || got == 0) return false;
        total += got;
    }
    return total == count;
}
static bool ReadPngFrame(HANDLE pipe, std::vector<BYTE>& frame, const std::atomic<bool>& stop) {
    static const BYTE signature[8] = {137,80,78,71,13,10,26,10};
    BYTE sig[8]{};
    if (!ReadExact(pipe, sig, 8, stop)) return false;
    while (memcmp(sig, signature, 8) != 0) {
        memmove(sig, sig + 1, 7);
        if (!ReadExact(pipe, sig + 7, 1, stop)) return false;
    }
    frame.assign(signature, signature + 8);

    for (;;) {
        BYTE header[8]{};
        if (!ReadExact(pipe, header, 8, stop)) return false;
        const uint32_t length = (uint32_t(header[0]) << 24) | (uint32_t(header[1]) << 16)
            | (uint32_t(header[2]) << 8) | uint32_t(header[3]);
        if (length > 64u * 1024u * 1024u) return false;
        frame.insert(frame.end(), header, header + 8);
        const size_t oldSize = frame.size();
        frame.resize(oldSize + size_t(length) + 4);
        if (!ReadExact(pipe, frame.data() + oldSize, length + 4, stop)) return false;
        if (memcmp(header + 4, "IEND", 4) == 0) return true;
    }
}
static HBITMAP DecodePng(const std::vector<BYTE>& bytes, int& width, int& height) {
    if (bytes.empty()) return nullptr;
    HGLOBAL memory = GlobalAlloc(GMEM_MOVEABLE, bytes.size());
    if (!memory) return nullptr;
    void* target = GlobalLock(memory);
    if (!target) { GlobalFree(memory); return nullptr; }
    memcpy(target, bytes.data(), bytes.size());
    GlobalUnlock(memory);

    IStream* stream = nullptr;
    if (CreateStreamOnHGlobal(memory, TRUE, &stream) != S_OK) {
        GlobalFree(memory);
        return nullptr;
    }
    Bitmap bitmap(stream);
    HBITMAP result = nullptr;
    if (bitmap.GetLastStatus() == Ok) {
        width = static_cast<int>(bitmap.GetWidth());
        height = static_cast<int>(bitmap.GetHeight());
        bitmap.GetHBITMAP(Color(0, 0, 0), &result);
    }
    stream->Release();
    return result;
}
static void StreamWorker(std::wstring adb, std::wstring serial) {
    const std::vector<std::wstring> args{adb, L"-s", serial, L"exec-out", L"sh", L"-c",
        L"while true; do screencap -p; sleep 0.12; done"};
    const std::wstring command = BuildCommand(args);
    while (!gStopStream.load()) {
        SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
        HANDLE readPipe = nullptr, writePipe = nullptr;
        if (!CreatePipe(&readPipe, &writePipe, &sa, 0)) {
            SetStatus(L"Не удалось создать канал ADB");
            break;
        }
        SetHandleInformation(readPipe, HANDLE_FLAG_INHERIT, 0);
        STARTUPINFOW si{};
        si.cb = sizeof(si);
        si.dwFlags = STARTF_USESTDHANDLES;
        si.hStdOutput = writePipe;
        HANDLE nullInput = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
            &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        HANDLE nullError = CreateFileW(L"NUL", GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE,
            &sa, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        si.hStdError = nullError;
        si.hStdInput = nullInput;
        PROCESS_INFORMATION pi{};
        std::wstring mutableCommand = command;
        const BOOL created = CreateProcessW(nullptr, mutableCommand.data(), nullptr, nullptr, TRUE,
            CREATE_NO_WINDOW, nullptr, ExeDirectory().c_str(), &si, &pi);
        CloseHandle(writePipe);
        if (nullInput != INVALID_HANDLE_VALUE) CloseHandle(nullInput);
        if (nullError != INVALID_HANDLE_VALUE) CloseHandle(nullError);
        if (!created) {
            CloseHandle(readPipe);
            SetStatus(L"Не удалось запустить ADB stream");
            break;
        }
        {
            std::lock_guard<std::mutex> lock(gProcessMutex);
            gStreamProcess = pi.hProcess;
        }
        SetStatus(L"USB подключён • получаем кадры…");

        while (!gStopStream.load()) {
            std::vector<BYTE> bytes;
            if (!ReadPngFrame(readPipe, bytes, gStopStream)) break;
            int w = 0, h = 0;
            HBITMAP bitmap = DecodePng(bytes, w, h);
            if (bitmap && gWindow) {
                auto* data = new FrameData{bitmap, w, h};
                if (!PostMessageW(gWindow, WM_FRAME_READY, 0, reinterpret_cast<LPARAM>(data))) {
                    DeleteObject(bitmap);
                    delete data;
                }
            }
        }
        TerminateProcess(pi.hProcess, 0);
        WaitForSingleObject(pi.hProcess, 1000);
        {
            std::lock_guard<std::mutex> lock(gProcessMutex);
            if (gStreamProcess == pi.hProcess) gStreamProcess = nullptr;
        }
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        CloseHandle(readPipe);
        if (!gStopStream.load()) {
            SetStatus(L"Переподключение видеопотока…");
            Sleep(900);
        }
    }
    if (gStopStream.load()) SetStatus(L"Трансляция остановлена");
}
static void StopStream() {
    gStopStream.store(true);
    {
        std::lock_guard<std::mutex> lock(gProcessMutex);
        if (gStreamProcess) TerminateProcess(gStreamProcess, 0);
    }
    if (gStreamThread.joinable()) gStreamThread.join();
}
static void StartStream() {
    StopStream();
    const int index = static_cast<int>(SendMessageW(gDeviceBox, CB_GETCURSEL, 0, 0));
    if (index < 0 || index >= static_cast<int>(gDevices.size())) {
        SetStatus(L"Сначала выбери подключённый телефон");
        return;
    }
    if (gDevices[index].state != L"device") {
        SetStatus(L"Разреши USB debugging на экране телефона и обнови список");
        return;
    }
    gStopStream.store(false);
    const auto serial = gDevices[index].serial;
    gStreamThread = std::thread(StreamWorker, gAdbPath, serial);
}
static void RefreshDevices() {
    std::string output;
    if (!RunCapture({gAdbPath, L"devices", L"-l"}, output)) {
        SetStatus(L"ADB не запустился. Проверь adb.exe рядом с программой");
        return;
    }
    gDevices.clear();
    SendMessageW(gDeviceBox, CB_RESETCONTENT, 0, 0);
    std::istringstream input(output);
    std::string line;
    std::getline(input, line);
    while (std::getline(input, line)) {
        std::istringstream row(line);
        std::string serial, state;
        row >> serial >> state;
        if (serial.empty() || state.empty()) continue;
        int n1 = MultiByteToWideChar(CP_UTF8, 0, serial.c_str(), -1, nullptr, 0);
        int n2 = MultiByteToWideChar(CP_UTF8, 0, state.c_str(), -1, nullptr, 0);
        std::wstring ws1(n1 > 0 ? n1 : 0, L'\0'), ws2(n2 > 0 ? n2 : 0, L'\0');
        if (n1 > 0) { MultiByteToWideChar(CP_UTF8, 0, serial.c_str(), -1, ws1.data(), n1); ws1.resize(n1 - 1); }
        if (n2 > 0) { MultiByteToWideChar(CP_UTF8, 0, state.c_str(), -1, ws2.data(), n2); ws2.resize(n2 - 1); }
        if (ws2 == L"device" || ws2 == L"unauthorized") {
            gDevices.push_back({ws1, ws2});
            std::wstring label = ws1 + (ws2 == L"device" ? L"  •  готов" : L"  •  разреши USB");
            SendMessageW(gDeviceBox, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(label.c_str()));
        }
    }
    if (!gDevices.empty()) {
        SendMessageW(gDeviceBox, CB_SETCURSEL, 0, 0);
        SetStatus(L"Устройство найдено • нажми СТАРТ");
    } else {
        SetStatus(L"Телефон не найден • проверь USB debugging и кабель");
    }
}
static int ReadPercent(HWND edit) {
    wchar_t text[32]{};
    GetWindowTextW(edit, text, 32);
    int value = _wtoi(text);
    return std::clamp(value, 0, 40);
}
static RECT ViewRect() {
    RECT client{};
    GetClientRect(gWindow, &client);
    return RECT{16, 132, std::max(32L, client.right - 16), std::max(150L, client.bottom - 16)};
}
static void CalculateTransform(const RECT& view) {
    gTransform = {};
    if (!gFrameBitmap || gFrameWidth <= 0 || gFrameHeight <= 0) return;
    const double vw = view.right - view.left, vh = view.bottom - view.top;
    double sx = 0, sy = 0, sw = gFrameWidth, sh = gFrameHeight;
    double dx = view.left, dy = view.top, dw = vw, dh = vh;
    const int mode = static_cast<int>(SendMessageW(gModeBox, CB_GETCURSEL, 0, 0));

    if (mode == 1) {
        const int percent = static_cast<int>(SendMessageW(gSizeSlider, TBM_GETPOS, 0, 0));
        const int edge = static_cast<int>(SendMessageW(gEdgeBox, CB_GETCURSEL, 0, 0));
        const double gapX = vw * percent / 100.0;
        const double gapY = vh * percent / 100.0;
        if (edge == 0) { dy += gapY; dh -= gapY; }
        else if (edge == 1) { dh -= gapY; }
        else if (edge == 2) { dx += gapX; dw -= gapX; }
        else { dw -= gapX; }
    } else if (mode == 2) {
        const int left = ReadPercent(gCropL), right = ReadPercent(gCropR);
        const int top = ReadPercent(gCropT), bottom = ReadPercent(gCropB);
        const int safeRight = std::min(right, 80 - left);
        const int safeBottom = std::min(bottom, 80 - top);
        sx = gFrameWidth * left / 100.0;
        sy = gFrameHeight * top / 100.0;
        sw = gFrameWidth * (100 - left - safeRight) / 100.0;
        sh = gFrameHeight * (100 - top - safeBottom) / 100.0;
    } else {
        const double scale = std::min(vw / sw, vh / sh);
        dw = sw * scale;
        dh = sh * scale;
        dx = view.left + (vw - dw) / 2.0;
        dy = view.top + (vh - dh) / 2.0;
    }

    if (mode == 2) {
        const double scale = std::min(vw / sw, vh / sh);
        dw = sw * scale;
        dh = sh * scale;
        dx = view.left + (vw - dw) / 2.0;
        dy = view.top + (vh - dh) / 2.0;
    }
    if (dw < 1 || dh < 1) return;
    gTransform = {sx, sy, sw, sh, dx, dy, dw, dh, true};
}
static bool MapPoint(int x, int y, int& outX, int& outY) {
    if (!gTransform.valid || x < gTransform.dx || y < gTransform.dy ||
        x >= gTransform.dx + gTransform.dw || y >= gTransform.dy + gTransform.dh) return false;
    outX = std::clamp(static_cast<int>(gTransform.sx + (x - gTransform.dx) * gTransform.sw / gTransform.dw), 0, gFrameWidth - 1);
    outY = std::clamp(static_cast<int>(gTransform.sy + (y - gTransform.dy) * gTransform.sh / gTransform.dh), 0, gFrameHeight - 1);
    return true;
}
static void DrawTextAt(HDC dc, const wchar_t* text, RECT rect, COLORREF color, int size = 18) {
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, color);
    HFONT font = CreateFontW(size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY, DEFAULT_PITCH, L"Segoe UI");
    HGDIOBJ old = SelectObject(dc, font);
    DrawTextW(dc, text, -1, &rect, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    SelectObject(dc, old);
    DeleteObject(font);
}
static void LayoutControls(HWND hwnd) {
    RECT rc{};
    GetClientRect(hwnd, &rc);
    const int width = rc.right;
    MoveWindow(gDeviceBox, 16, 18, std::max(170, std::min(300, width - 800)), 260, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_REFRESH), 326, 16, 88, 30, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_START), 420, 16, 92, 30, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_STOP), 518, 16, 92, 30, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_BACK), 622, 16, 72, 30, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_HOME), 700, 16, 72, 30, TRUE);
    MoveWindow(GetDlgItem(hwnd, ID_RECENTS), 778, 16, 82, 30, TRUE);
    MoveWindow(gStatus, 872, 16, std::max(100, width - 888), 30, TRUE);

    MoveWindow(gModeBox, 16, 66, 160, 260, TRUE);
    MoveWindow(gEdgeBox, 184, 66, 130, 260, TRUE);
    MoveWindow(gSizeSlider, 326, 62, 215, 34, TRUE);
    MoveWindow(GetDlgItem(hwnd, 1090), 550, 66, 100, 25, TRUE);

    const int labelsX[] = {658, 758, 858, 958};
    const int editsX[] = {676, 776, 876, 976};
    const int editIds[] = {ID_CROP_L, ID_CROP_R, ID_CROP_T, ID_CROP_B};
    const wchar_t* labels[] = {L"L", L"R", L"T", L"B"};
    for (int i = 0; i < 4; ++i) {
        MoveWindow(GetDlgItem(hwnd, 1100 + i), labelsX[i], 68, 16, 22, TRUE);
        MoveWindow(GetDlgItem(hwnd, editIds[i]), editsX[i], 65, 48, 25, TRUE);
    }
}
static HWND MakeButton(HWND parent, int id, const wchar_t* text) {
    return CreateWindowW(L"BUTTON", text, WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
        0, 0, 80, 28, parent, reinterpret_cast<HMENU>(static_cast<INT_PTR>(id)),
        GetModuleHandleW(nullptr), nullptr);
}
static LRESULT CALLBACK WindowProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
    case WM_CREATE: {
        gWindow = hwnd;
        gDeviceBox = CreateWindowW(L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | WS_VSCROLL,
            0, 0, 280, 250, hwnd, reinterpret_cast<HMENU>(ID_DEVICE), GetModuleHandleW(nullptr), nullptr);
        MakeButton(hwnd, ID_REFRESH, L"ОБНОВИТЬ");
        MakeButton(hwnd, ID_START, L"СТАРТ");
        MakeButton(hwnd, ID_STOP, L"СТОП");
        MakeButton(hwnd, ID_BACK, L"НАЗАД");
        MakeButton(hwnd, ID_HOME, L"HOME");
        MakeButton(hwnd, ID_RECENTS, L"ОКНА");
        gStatus = CreateWindowW(L"STATIC", L"Проверяю ADB…", WS_CHILD | WS_VISIBLE | SS_LEFT,
            0, 0, 200, 28, hwnd, nullptr, GetModuleHandleW(nullptr), nullptr);
        gModeBox = CreateWindowW(L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST,
            0, 0, 150, 180, hwnd, reinterpret_cast<HMENU>(ID_MODE), GetModuleHandleW(nullptr), nullptr);
        SendMessageW(gModeBox, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Обычный экран"));
        SendMessageW(gModeBox, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Dead Zone • сжатие"));
        SendMessageW(gModeBox, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(L"Обрезка краёв"));
        SendMessageW(gModeBox, CB_SETCURSEL, 0, 0);
        gEdgeBox = CreateWindowW(L"COMBOBOX", L"", WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST,
            0, 0, 120, 180, hwnd, reinterpret_cast<HMENU>(ID_EDGE), GetModuleHandleW(nullptr), nullptr);
        for (const wchar_t* edge : {L"Сверху", L"Снизу", L"Слева", L"Справа"})
            SendMessageW(gEdgeBox, CB_ADDSTRING, 0, reinterpret_cast<LPARAM>(edge));
        SendMessageW(gEdgeBox, CB_SETCURSEL, 1, 0);
        gSizeSlider = CreateWindowW(TRACKBAR_CLASSW, L"", WS_CHILD | WS_VISIBLE | TBS_AUTOTICKS,
            0, 0, 210, 30, hwnd, reinterpret_cast<HMENU>(ID_SIZE), GetModuleHandleW(nullptr), nullptr);
        SendMessageW(gSizeSlider, TBM_SETRANGE, TRUE, MAKELONG(5, 45));
        SendMessageW(gSizeSlider, TBM_SETPOS, TRUE, 18);
        const wchar_t cropLabels[] = L"LRTB";
        for (int i = 0; i < 4; ++i) {
            wchar_t label[2] = {cropLabels[i], L'\0'};
            CreateWindowW(L"STATIC", label, WS_CHILD | WS_VISIBLE, 0, 0, 16, 22,
                hwnd, reinterpret_cast<HMENU>(1100 + i), GetModuleHandleW(nullptr), nullptr);
        }
        gCropL = CreateWindowW(L"EDIT", L"0", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_NUMBER,
            0, 0, 45, 24, hwnd, reinterpret_cast<HMENU>(ID_CROP_L), GetModuleHandleW(nullptr), nullptr);
        gCropR = CreateWindowW(L"EDIT", L"0", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_NUMBER,
            0, 0, 45, 24, hwnd, reinterpret_cast<HMENU>(ID_CROP_R), GetModuleHandleW(nullptr), nullptr);
        gCropT = CreateWindowW(L"EDIT", L"0", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_NUMBER,
            0, 0, 45, 24, hwnd, reinterpret_cast<HMENU>(ID_CROP_T), GetModuleHandleW(nullptr), nullptr);
        gCropB = CreateWindowW(L"EDIT", L"0", WS_CHILD | WS_VISIBLE | WS_BORDER | ES_NUMBER,
            0, 0, 45, 24, hwnd, reinterpret_cast<HMENU>(ID_CROP_B), GetModuleHandleW(nullptr), nullptr);
        LayoutControls(hwnd);
        return 0;
    }
    case WM_SIZE:
        LayoutControls(hwnd);
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    case WM_COMMAND: {
        const int id = LOWORD(wParam);
        if (id == ID_REFRESH) RefreshDevices();
        else if (id == ID_START) StartStream();
        else if (id == ID_STOP) StopStream();
        else if (id == ID_BACK) {
            const int i = static_cast<int>(SendMessageW(gDeviceBox, CB_GETCURSEL, 0, 0));
            if (i >= 0 && i < static_cast<int>(gDevices.size())) RunAdbAsync(gDevices[i].serial, {L"input",L"keyevent",L"4"});
        } else if (id == ID_HOME || id == ID_RECENTS) {
            const int i = static_cast<int>(SendMessageW(gDeviceBox, CB_GETCURSEL, 0, 0));
            if (i >= 0 && i < static_cast<int>(gDevices.size()))
                RunAdbAsync(gDevices[i].serial, {L"input",L"keyevent", id == ID_HOME ? L"3" : L"187"});
        } else if (id == ID_MODE || id == ID_EDGE || id == ID_CROP_L || id == ID_CROP_R || id == ID_CROP_T || id == ID_CROP_B) {
            InvalidateRect(hwnd, nullptr, TRUE);
        }
        return 0;
    }
    case WM_HSCROLL:
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    case WM_FRAME_READY: {
        auto* data = reinterpret_cast<FrameData*>(lParam);
        if (data) {
            if (gFrameBitmap) DeleteObject(gFrameBitmap);
            gFrameBitmap = data->bitmap;
            gFrameWidth = data->width;
            gFrameHeight = data->height;
            delete data;
            InvalidateRect(hwnd, nullptr, FALSE);
        }
        return 0;
    }
    case WM_STATUS_TEXT: {
        std::unique_ptr<std::wstring> text(reinterpret_cast<std::wstring*>(lParam));
        if (text) SetWindowTextW(gStatus, text->c_str());
        return 0;
    }
    case WM_LBUTTONDOWN: {
        POINT p{GET_X_LPARAM(lParam), GET_Y_LPARAM(lParam)};
        const RECT view = ViewRect();
        if (PtInRect(&view, p)) {
            SetCapture(hwnd);
            int mappedX = 0, mappedY = 0;
            gMousePressed = MapPoint(p.x, p.y, mappedX, mappedY);
            if (gMousePressed) { gMouseDown.x = mappedX; gMouseDown.y = mappedY; }
            gMouseDownTime = GetTickCount();
        }
        return 0;
    }
    case WM_LBUTTONUP: {
        if (gMousePressed) {
            ReleaseCapture();
            POINT end{GET_X_LPARAM(lParam), GET_Y_LPARAM(lParam)};
            int x2 = 0, y2 = 0;
            if (MapPoint(end.x, end.y, x2, y2)) {
                const int index = static_cast<int>(SendMessageW(gDeviceBox, CB_GETCURSEL, 0, 0));
                if (index >= 0 && index < static_cast<int>(gDevices.size()) && gDevices[index].state == L"device") {
                    const auto serial = gDevices[index].serial;
                    if (abs(x2 - gMouseDown.x) + abs(y2 - gMouseDown.y) < 14) {
                        RunAdbAsync(serial, {L"input", L"tap", std::to_wstring(gMouseDown.x), std::to_wstring(gMouseDown.y)});
                    } else {
                        const DWORD duration = std::clamp<DWORD>(GetTickCount() - gMouseDownTime, 80, 1000);
                        RunAdbAsync(serial, {L"input", L"swipe", std::to_wstring(gMouseDown.x), std::to_wstring(gMouseDown.y),
                            std::to_wstring(x2), std::to_wstring(y2), std::to_wstring(duration)});
                    }
                }
            }
            gMousePressed = false;
        }
        return 0;
    }
    case WM_PAINT: {
        PAINTSTRUCT ps{};
        HDC dc = BeginPaint(hwnd, &ps);
        RECT client{};
        GetClientRect(hwnd, &client);
        HBRUSH bg = CreateSolidBrush(RGB(8,8,8));
        FillRect(dc, &client, bg);
        DeleteObject(bg);
        RECT view = ViewRect();
        HBRUSH panel = CreateSolidBrush(RGB(14,14,14));
        FillRect(dc, &view, panel);
        DeleteObject(panel);
        CalculateTransform(view);
        if (gFrameBitmap && gTransform.valid) {
            Graphics graphics(dc);
            graphics.SetInterpolationMode(InterpolationModeHighQualityBicubic);
            Bitmap bitmap(gFrameBitmap, nullptr);
            graphics.DrawImage(&bitmap,
                Rect(static_cast<INT>(gTransform.dx), static_cast<INT>(gTransform.dy),
                     static_cast<INT>(gTransform.dw), static_cast<INT>(gTransform.dh)),
                static_cast<INT>(gTransform.sx), static_cast<INT>(gTransform.sy),
                static_cast<INT>(gTransform.sw), static_cast<INT>(gTransform.sh), UnitPixel);
            wchar_t dimensions[80]{};
            wsprintfW(dimensions, L"%d × %d", gFrameWidth, gFrameHeight);
            RECT label{view.left + 12, view.top + 10, view.left + 180, view.top + 34};
            DrawTextAt(dc, dimensions, label, RGB(150,150,150), 11);
        } else {
            RECT label = view;
            DrawTextAt(dc, L"Подключи Android по USB • включи USB debugging • нажми СТАРТ",
                label, RGB(120,120,120), 17);
        }
        HPEN pen = CreatePen(PS_SOLID, 1, RGB(48,48,48));
        HGDIOBJ old = SelectObject(dc, pen);
        HGDIOBJ oldBrush = SelectObject(dc, GetStockObject(HOLLOW_BRUSH));
        Rectangle(dc, view.left, view.top, view.right, view.bottom);
        SelectObject(dc, oldBrush);
        SelectObject(dc, old);
        DeleteObject(pen);
        EndPaint(hwnd, &ps);
        return 0;
    }
    case WM_DESTROY:
        StopStream();
        if (gFrameBitmap) { DeleteObject(gFrameBitmap); gFrameBitmap = nullptr; }
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wParam, lParam);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int show) {
    INITCOMMONCONTROLSEX controls{sizeof(controls), ICC_BAR_CLASSES};
    InitCommonControlsEx(&controls);
    GdiplusStartupInput gdiplusInput;
    if (GdiplusStartup(&gGdiToken, &gdiplusInput, nullptr) != Ok) return 1;

    gAdbPath = ExeDirectory() + L"\\adb.exe";
    if (GetFileAttributesW(gAdbPath.c_str()) == INVALID_FILE_ATTRIBUTES) {
        gAdbPath = ExeDirectory() + L"\\platform-tools\\adb.exe";
    }
    if (GetFileAttributesW(gAdbPath.c_str()) == INVALID_FILE_ATTRIBUTES) {
        gAdbPath = L"adb.exe";
    }

    WNDCLASSEXW wc{sizeof(wc)};
    wc.lpfnWndProc = WindowProc;
    wc.hInstance = instance;
    wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
    wc.hbrBackground = reinterpret_cast<HBRUSH>(COLOR_WINDOW + 1);
    wc.lpszClassName = L"TouchBridgeNativeWindow";
    RegisterClassExW(&wc);

    HWND window = CreateWindowExW(0, wc.lpszClassName, L"TouchBridge PC • Native C++",
        WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT, 1280, 820,
        nullptr, nullptr, instance, nullptr);
    if (!window) { GdiplusShutdown(gGdiToken); return 1; }
    ShowWindow(window, show);
    UpdateWindow(window);

    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    GdiplusShutdown(gGdiToken);
    return static_cast<int>(message.wParam);
}
