package com.jbrain.app

/** Whether a page's file picker should offer the camera beside the files. */
object PhotoPick {
    /** A picker that names no type takes anything, a photo included: the omnibox's paperclip is
     * one, and Chrome offered the camera there, so the app's own chooser must too. */
    fun takes(acceptTypes: Array<String>): Boolean {
        val types = acceptTypes.flatMap { it.split(',') }.map { it.trim().lowercase() }.filter { it.isNotEmpty() }
        return types.isEmpty() || types.any { it == "*/*" || it.startsWith("image/") || it in IMAGE_EXTENSIONS }
    }

    private val IMAGE_EXTENSIONS = setOf(".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp")
}
