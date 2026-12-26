#include <fluidsynth.h>

#include <string_view>

// The settings name every audio and MIDI driver of the library, so they link all of them; on Linux
// ALSA is one. No driver is started: a machine without a sound card runs this too.
int main() {
    fluid_settings_t *settings = new_fluid_settings();
    if (settings == nullptr) {
        return 1;
    }
    bool alsa = false;
    fluid_settings_foreach_option(settings, "midi.driver", &alsa,
                                  [](void *found, const char *, const char *option) {
                                      if (std::string_view(option) == "alsa_seq") {
                                          *static_cast<bool *>(found) = true;
                                      }
                                  });
    delete_fluid_settings(settings);
#ifdef __linux__
    return alsa ? 0 : 2;
#else
    return 0;
#endif
}
