// SPDX-License-Identifier: GPL-3.0-only
// JBrain Keyboard: not in the FUTO swipe library. Builds the word trie its beam search walks from
// the words the keyboard hands over (its own dictionaries), so swiping knows the same words typing
// does. Compiled into libswipe_jni.so by build.sh.
#include <jni.h>

#include <string>

#include "swipe_decoder/trie.hpp"

using swipe_decoder::Trie;

extern "C" {

// words are already reduced to the layout's letters, lowercase; freqs are the dictionary's 0-255
// probabilities, which the library takes as the log frequency directly.
JNIEXPORT jlong JNICALL
Java_helium314_keyboard_latin_utils_JBrainFutoSwipe_nativeNewTrie(
    JNIEnv* env, jclass, jstring letters, jobjectArray words, jfloatArray freqs) {
    const char* letters_c = env->GetStringUTFChars(letters, nullptr);
    if (!letters_c) return 0;
    auto* trie = new Trie(std::string(letters_c));
    env->ReleaseStringUTFChars(letters, letters_c);
    // A node's children are a fixed array, which insert indexes unchecked.
    if (trie->num_chars() > swipe_decoder::MAX_CHARS) {
        delete trie;
        return 0;
    }

    const jsize n = env->GetArrayLength(words);
    if (env->GetArrayLength(freqs) != n) {
        delete trie;
        return 0;
    }
    jfloat* f = env->GetFloatArrayElements(freqs, nullptr);
    if (!f) {
        delete trie;
        return 0;
    }
    trie->reserve_nodes(static_cast<size_t>(n) * 4 + 16);
    for (jsize i = 0; i < n; ++i) {
        auto word = static_cast<jstring>(env->GetObjectArrayElement(words, i));
        if (!word) continue;
        const char* w = env->GetStringUTFChars(word, nullptr);
        if (w) {
            trie->insert(std::string(w), f[i], true);
            env->ReleaseStringUTFChars(word, w);
        }
        env->DeleteLocalRef(word);
    }
    env->ReleaseFloatArrayElements(freqs, f, JNI_ABORT);
    return static_cast<jlong>(reinterpret_cast<uintptr_t>(trie));
}

// The ITrie the engine's setMode takes; it lives inside the Trie, so it is good until nativeFreeTrie.
JNIEXPORT jlong JNICALL
Java_helium314_keyboard_latin_utils_JBrainFutoSwipe_nativeITrie(JNIEnv*, jclass, jlong handle) {
    auto* trie = reinterpret_cast<Trie*>(static_cast<uintptr_t>(handle));
    return trie ? static_cast<jlong>(reinterpret_cast<uintptr_t>(trie->itrie())) : 0;
}

JNIEXPORT void JNICALL
Java_helium314_keyboard_latin_utils_JBrainFutoSwipe_nativeFreeTrie(JNIEnv*, jclass, jlong handle) {
    delete reinterpret_cast<Trie*>(static_cast<uintptr_t>(handle));
}

}
