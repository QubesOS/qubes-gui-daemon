/*
 * Runs the event handlers of gui-daemon/xside.c against a real X server.
 * Each argument is a command. It prints what qubes-guid sends to the qube
 * because of it, one line per message. A command that starts with + leaves its
 * X events unread until the next command without +, like a busy qubes-guid.
 *   down KEYSYM         press a key, like the keyboard (XTest)
 *   focus vm|vm2|other  give the focus to the first or second qube window,
 *                       or to another client
 *   point vm|vm2|other  move the pointer into one of the windows
 *   grab|ungrab         the other client grabs or releases the keyboard
 *   xembed              XEMBED_FOCUS_IN for the first window
 */
#define main guid_main
#define real_write_message fake_write_message
#include "../../gui-daemon/xside.c"
#undef main
#include <X11/XKBlib.h>
#include <X11/extensions/XTest.h>

static Display *dom0;
static Window other;
static struct windowdata vm[2];

static const char *key_name(int keycode)
{
    const char *name = XKeysymToString(XkbKeycodeToKeysym(dom0, keycode, 0, 0));

    return name ? name : "NoSymbol";
}

int fake_write_message(libvchan_t *UNUSED(vchan), char *hdr, int UNUSED(size),
                       char *data, int UNUSED(datasize))
{
    struct msg_keypress *key = (struct msg_keypress *) data;
    struct msg_crossing *crossing = (struct msg_crossing *) data;
    struct msg_focus *focus = (struct msg_focus *) data;

    switch (((struct msg_hdr *) hdr)->type) {
    case MSG_KEYMAP_NOTIFY:
        printf("keymap");
        for (int kc = 0; kc < 256; kc++)
            if (data[kc / 8] & (1 << (kc % 8)))
                printf(" %s", key_name(kc));
        puts("");
        break;
    case MSG_KEYPRESS:
        printf("%s %s\n", key->type == KeyPress ? "press" : "release", key_name(key->keycode));
        break;
    case MSG_CROSSING:
        printf("%s %d\n", crossing->type == EnterNotify ? "enter" : "leave", crossing->focus);
        break;
    case MSG_FOCUS:
        puts(focus->type == FocusIn ? "focus in" : "focus out");
    }
    return 0;
}

static void run(const char *cmd)
{
    char verb[8] = "", arg[16] = "";
    int x = 100, y = 100;

    int unread = *cmd == '+';

    sscanf(cmd + unread, "%7s %15s", verb, arg);
    if (!strcmp(verb, "down"))
        XTestFakeKeyEvent(dom0, XKeysymToKeycode(dom0, XStringToKeysym(arg)), True, 0);
    else if (!strcmp(verb, "focus"))
        XSetInputFocus(dom0, !strcmp(arg, "other") ? other : vm[!strcmp(arg, "vm2")].local_winid,
                       RevertToNone, CurrentTime);
    else if (!strcmp(verb, "point")) {
        if (strcmp(arg, "other"))
            x = 320 + 100 * !strcmp(arg, "vm2"), y = 320;
        XTestFakeMotionEvent(dom0, -1, x, y, 0);
    } else if (!strcmp(verb, "xembed")) {
        XClientMessageEvent msg = {
            .type = ClientMessage, .window = vm[0].local_winid, .format = 32,
            .message_type = ghandles.xembed_message,
            .data.l = {CurrentTime, XEMBED_FOCUS_IN},
        };
        XSendEvent(dom0, msg.window, False, NoEventMask, (XEvent *) &msg);
    } else if (!strcmp(verb, "grab"))
        XGrabKeyboard(dom0, other, False, GrabModeAsync, GrabModeAsync, CurrentTime);
    else if (!strcmp(verb, "ungrab"))
        XUngrabKeyboard(dom0, CurrentTime);
    XSync(dom0, False);
    XSync(ghandles.display, False);
    while (!unread && XPending(ghandles.display))
        process_xevent(&ghandles);
}

int main(int argc, char **argv)
{
    load_default_config_values(&ghandles);
    ghandles.display = XOpenDisplay(NULL);
    dom0 = XOpenDisplay(NULL);
    ghandles.root_win = DefaultRootWindow(ghandles.display);
    XStringListToTextProperty((char *[]){"test"}, 1, &ghandles.hostname);
    intern_global_atoms(&ghandles);
    get_frame_gc(&ghandles, "red");
    ghandles.wid2windowdata = list_new();
    other = XCreateSimpleWindow(ghandles.display, ghandles.root_win, 0, 0, 200, 200, 0, 0, 0);
    XMapWindow(ghandles.display, other);
    for (int i = 0; i < 2; i++) {
        vm[i] = (struct windowdata) {
            .x = 300 + 100 * i, .y = 300, .width = 40, .height = 40,
            .is_mapped = 1, .override_redirect = 1,
            .shmseg = QUBES_NO_SHM_SEGMENT, .remote_winid = i + 1,
        };
        vm[i].local_winid = mkwindow(&ghandles, &vm[i]);
        list_insert(ghandles.wid2windowdata, vm[i].local_winid, &vm[i]);
        XMapWindow(ghandles.display, vm[i].local_winid);
    }
    XSync(ghandles.display, False);
    XSetInputFocus(dom0, other, RevertToNone, CurrentTime);
    XTestFakeMotionEvent(dom0, -1, 100, 100, 0);
    for (int i = 1; i < argc; i++)
        run(argv[i]);
    return 0;
}
