---
title:  Moodle LTI Setup for CodeHelp
summary:  Step-by-step instructions for creating an LTI connection to CodeHelp from a Moodle course.
category:  Connecting Students
---

# Moodle LTI Setup for CodeHelp

To set up your Moodle course to use CodeHelp, you need to add CodeHelp to the course as an "LTI External tool" and then create an activity that uses it.
These instructions are for Moodle 4.3 and later.

At some schools, this may require your IT staff's help if they have restricted this functionality in your Moodle site.
If at any step of these instructions an option shown here is not available in your course, that may be why.
If adding CodeHelp as an External Tool is not possible at your institution, you can use the <a href="manual_class_creation">manual class creation process</a> instead.

## 1. Add CodeHelp to your course

1. In your course's navigation menu, select **More &gt; LTI External tools**, then press the "Add tool" button.

   <p class="hasimg">
   <img class="docimg" style="width: 100%;" alt='Screenshot: The "More" menu in a Moodle course, highlighting "LTI External tools"' src='/static/moodle_LTI_01_course_menu.png'>
   </p>

2. Configure the tool with the following values:
   * **Tool name:** CodeHelp
   * **Tool URL:** https://codehelp.app/lti/
   * **LTI version:** LTI 1.0/1.1
   * **Consumer key** and **Shared secret:** (these will be provided to you by CodeHelp when you register to integrate with your LMS)
   * **Default launch container:** New window
   * **Privacy &gt; Share launcher's name with tool:** Always
   * **Privacy &gt; Share launcher's email with tool:** Always
   * **Privacy &gt; Accept grades from the tool:** Never
   * All other fields can be left with their default values.

   <p class="notification is-warning"><b>Important:</b> Moodle sets both of the "Share launcher's..." options to "Never" by default.  CodeHelp uses names and email addresses to identify users, and it will not work if neither is shared.</p>

   <p class="hasimg">
   <img class="docimg" style="width: 100%;" alt='Screenshot: The form for adding a new LTI External tool, highlighting settings to change' src='/static/moodle_LTI_02_tool_settings.png'>
   </p>

3. Save your changes.  CodeHelp will now be in your course's list of LTI External tools.  Leave its "Show in activity chooser" option turned on.

## 2. Add a link to CodeHelp

1. In your course, turn on "Edit mode" and choose to add an activity or resource (in recent versions of Moodle, press "Add content" and then "Activity or resource").  Select "CodeHelp" in the activity chooser, and press "Add" if that button is shown.

2. Enter an **Activity name** (this is how the link will be shown in your course), and save the activity.

Anyone in the course (student, TA, or instructor) can use this link to access CodeHelp and authenticate automatically.
Anyone registered with the course as a TA or instructor will have access to CodeHelp's instructor interfaces.

## If you already have a CodeHelp activity

In older versions of Moodle, CodeHelp was set up directly in an "External tool" activity.
Moodle 4.3 and later no longer allow creating activities that way or changing their tool settings, but existing ones should continue to work.

If you need to replace one, follow the steps above in the same course, using the same consumer key and shared secret and sharing both names and email addresses.
The new link will then connect to the same class in CodeHelp.
