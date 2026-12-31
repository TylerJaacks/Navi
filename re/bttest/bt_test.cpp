#include "BTController.h"
#include <cassert>
#include <cstdio>
using namespace melonDS::NDSCart;
static std::vector<uint8_t> readpkt(BTController& c){
    c.Select(); c.Transfer(2); c.Transfer(0);
    unsigned n = c.Transfer(0) << 8; n |= c.Transfer(0);
    std::vector<uint8_t> v; for (unsigned i=0;i<n;i++) v.push_back(c.Transfer(0));
    c.Release(); return v; }
static void writepkt(BTController& c, std::vector<uint8_t> d){
    c.Select(); c.Transfer(0xFF); c.Release();
    c.Select(); c.Transfer(1); c.Transfer(0); c.Transfer(d.size()>>8); c.Transfer(d.size()&255);
    for (auto b: d) c.Transfer(b); c.Release(); }
int main(){
    BTController c; c.Reset();
    assert(!c.IRQLine()); assert(readpkt(c).empty());
    writepkt(c, {1, 0x03, 0x0C, 0});                       // HCI Reset
    assert(c.IRQLine());
    auto r = readpkt(c);
    assert((r == std::vector<uint8_t>{4, 0x0E, 4, 1, 0x03, 0x0C, 0}));
    assert(!c.IRQLine());
    writepkt(c, {1, 0x09, 0x10, 0});                       // Read BD_ADDR
    r = readpkt(c); assert(r.size() == 13 && r[6] == 0 && r[7] == c.LocalAddr[0]);
    writepkt(c, {1, 0x01, 0x04, 5, 0x33, 0x8B, 0x9E, 8, 0}); // Inquiry
    r = readpkt(c); assert(r[1] == 0x0F);
    assert(!c.IRQLine()); c.Tick(); assert(c.IRQLine());
    r = readpkt(c); assert(r[1] == 0x02 && r[13] == 0x08 && r[14] == 0x04 && r[15] == 0x20);
    r = readpkt(c); assert(r[1] == 0x01);
    puts("BTController test OK"); }
