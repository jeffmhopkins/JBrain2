# Keep native methods
-keepclassmembers class * {
    native <methods>;
}

# Keep classes that are used as a parameter type of methods that are also marked as keep
# to preserve changing those methods' signature.
-keep class helium314.keyboard.latin.dictionary.Dictionary
-keep class helium314.keyboard.latin.NgramContext
-keep class helium314.keyboard.latin.makedict.ProbabilityInfo

# after upgrading to gradle 8, stack traces contain "unknown source"
-keepattributes SourceFile,LineNumberTable
-dontobfuscate

# JBrain Keyboard: FUTO Swipe's native half builds these and reads their fields by name, which R8
# can't see (JBrainFutoSwipe.kt).
-keep class org.futo.ml.inference.SwipeDecoder$Result { <init>(java.lang.String, float, float, float); *; }
-keep class org.futo.ml.inference.SwipeDecoder$SwipeSeg { <fields>; }

# JBrain Keyboard: ONNX Runtime's native half finds its Java classes by name, and its AAR ships no
# rules of its own (JBrainCleverSwipe).
-keep class ai.onnxruntime.** { *; }
-dontwarn ai.onnxruntime.**
