' ---------------------------------------------------------------- many parts, and how they go together
' The steps of each part are in a file of their own in the folder "steps", one call of the routines above on each line, and
' parts.txt there says which parts there are and where each piece goes. progress.txt keeps what is done, so that a run that
' was broken off goes on where it was.

' What SolidWorks holds of Windows, of which a program may have 10,000 each: 0 for what it draws with, and 1 for windows.
Private Declare PtrSafe Function GetCurrentProcess Lib "kernel32" () As LongPtr
Private Declare PtrSafe Function GetGuiResources Lib "user32" (ByVal hProcess As LongPtr, ByVal uiFlags As Long) As Long

Dim Folder As String
Dim Title As String
Dim RunTag As String
Dim Progress As Object
Dim Started As Object
Dim Leaves As Object
Dim RightOnes As Object
Dim RightPlaced As Long
Dim InRight As Long
Dim Lost As Object
Dim PartTotal As Long
Dim PartCount As Long
Dim PartsGood As Long
Dim PartsNew As Long
Dim Problems As String
Dim ProblemCount As Long
Dim StopAll As Boolean
Dim Bar As Object
Dim Newest1 As Long
Dim PutNew As Long
Dim Resting As Boolean
Dim PartRows As Long
Dim RowsThen As Object
Dim LastDrawn As Double

Dim Asm As Object
Dim AsmName As String
Dim AsmTag As String
Dim PutFile() As String
Dim PutAt() As Variant
Dim PutCount As Long
Dim Placed As Long
Dim Wanted As Long

Sub Engine(ByVal name As String)
    Dim text As String
    Dim w As Variant
    Title = name
    ' The very first thing, so that there is no doubt whether it runs.
    MsgBox Title & " starts when you press OK. What it is making shows at the bottom of the window, and a message says when it is done."
    Set App = Application.SldWorks
    Folder = FindFolder(0)
    If Folder = "" Then
        MsgBox Title & ": the folder ""steps"" is not beside this macro. Take everything out of the zip first, keep it in one folder, and run the macro from there."
        Exit Sub
    End If
    text = StillOpen(0)
    If text <> "" Then
        MsgBox Title & ": " & text & " is still open in SolidWorks from an earlier run. SolidWorks cannot have two files of one name open, so choose Window > Close All first and then run this again."
        Exit Sub
    End If
    On Error Resume Next
    MkDir Folder & "SolidWorks"
    On Error GoTo 0
    Set Lost = CreateObject("Scripting.Dictionary")
    Set Leaves = CreateObject("Scripting.Dictionary")
    Set RightOnes = CreateObject("Scripting.Dictionary")
    ReadProgress 0
    Open Folder & "steps\parts.txt" For Input As #3
    Do While Not EOF(3) And Not StopAll
        Line Input #3, text
        w = Split(text, vbTab)
        If w(0) = "engine" Then
            RunTag = w(1)
            PartTotal = CLng(w(2))
            Wanted = CLng(w(3))
            AddLine Folder & "report.txt", Title & ", SolidWorks " & App.RevisionNumber & ", script " & RunTag
        ElseIf w(0) = "part" Then
            OnePart w(1), CLng(w(2)), w(3), w(4)
        ElseIf w(0) = "pause" Then
            AskToGoOn 0
        ElseIf w(0) = "assembly" Then
            AsmName = w(1)
            AsmTag = w(2)
            PutCount = 0
        ElseIf w(0) = "piece" Then
            AddPiece w
        ElseIf w(0) = "end" Then
            OneAssembly 0
        End If
    Loop
    Close #3
    Summary 0
End Sub

Function FindFolder(ByVal n As Long) As String
    Dim path As String
    Dim options As Long
    Dim config As String
    Dim shown As String
    FindFolder = ""
    On Error Resume Next
    path = App.GetCurrentMacroPathName
    path = Left(path, InStrRev(path, "\"))
    If path <> "" Then
        If Dir(path & "steps\parts.txt") <> "" Then
            FindFolder = path
            Exit Function
        End If
    End If
    path = ""
    path = App.GetOpenFileName("Choose parts.txt in the folder steps", "", "parts.txt (*.txt)|*.txt|", options, config, shown)
    If LCase(Right(path, 15)) = "steps\parts.txt" Then
        FindFolder = Left(path, Len(path) - 15)
    End If
End Function

' progress.txt has a line for each thing that was started and for each that was done. The last one counts.
Sub ReadProgress(ByVal n As Long)
    Dim text As String
    Dim w As Variant
    Set Progress = CreateObject("Scripting.Dictionary")
    Set Started = CreateObject("Scripting.Dictionary")
    Set RowsThen = CreateObject("Scripting.Dictionary")
    If Dir(Folder & "progress.txt") = "" Then
        Exit Sub
    End If
    Open Folder & "progress.txt" For Input As #1
    Do While Not EOF(1)
        Line Input #1, text
        w = Split(text, vbTab)
        If UBound(w) >= 2 Then
            If w(0) = "start" Then
                CountUp Started, w(1) & w(2), 1
            Else
                If Progress.Exists(w(1)) Then
                    Progress.Remove w(1)
                End If
                Progress.Add w(1), text
                ' Only a part has a row for its start.
                If Started.Exists(w(1) & w(2)) Then
                    PartRows = PartRows + 1
                Else
                    If RowsThen.Exists(w(1)) Then
                        RowsThen.Remove w(1)
                    End If
                    RowsThen.Add w(1), PartRows
                End If
                If Started.Exists(w(1) & w(2)) Then
                    Started.Remove w(1) & w(2)
                End If
            End If
        End If
    Loop
    Close #1
End Sub

Sub SetDone(ByVal how As String, ByVal name As String, ByVal tag As String, ByVal count As Long, ByVal says As String)
    AddLine Folder & "progress.txt", how & vbTab & name & vbTab & tag & vbTab & RunTag & vbTab & count & vbTab & says
End Sub

' Whether something is there from a run before: it came out right from the same steps, or this very script made it.
Function DoneBefore(ByVal name As String, ByVal tag As String, ByVal file As String) As Boolean
    Dim w As Variant
    DoneBefore = False
    If Progress.Exists(name) Then
        w = Split(Progress.Item(name), vbTab)
        If w(2) = tag And (w(0) = "good" Or w(3) = RunTag) Then
            If Dir(Folder & "SolidWorks\" & file) <> "" Or w(0) = "none" Then
                DoneBefore = True
            End If
        End If
    End If
End Function

Sub Problem(ByVal text As String)
    ProblemCount = ProblemCount + 1
    If ProblemCount <= 12 Then
        Problems = Problems & vbCrLf & "- " & text
    End If
    AddLine Folder & "report.txt", "! " & text
End Sub

' Says at the bottom of the window what is being made, with a bar that fills up, so that a run that works does not look
' like one that hangs.
Sub ShowBusy(ByVal text As String, ByVal steps As Long)
    Dim ok As Boolean
    On Error Resume Next
    HideBusy 0
    App.Frame.SetStatusBarText Title & ": " & text
    ok = App.GetUserProgressBar(Bar)
    Bar.Start 0, steps, Title & ": " & text
    DoEvents
End Sub

Sub StepBusy(ByVal at As Long)
    Dim n As Long
    On Error Resume Next
    ' Once a second is enough to see that it works, and the less SolidWorks has to draw in between, the better.
    If Timer >= LastDrawn And Timer < LastDrawn + 1 Then
        Exit Sub
    End If
    LastDrawn = Timer
    n = Bar.UpdateProgress(at)
    ' Lets Windows draw. Nothing is selected between two steps, so a click does no harm.
    DoEvents
End Sub

Sub HideBusy(ByVal n As Long)
    On Error Resume Next
    If Not Bar Is Nothing Then
        Bar.End
    End If
    Set Bar = Nothing
End Sub

' ---------------------------------------------------------------- one part

Function Since(ByVal began As Double) As Long
    Dim s As Double
    s = Timer - began
    If s < 0 Then
        ' The clock starts again at midnight.
        s = s + 86400
    End If
    Since = Int(s)
End Function

Sub OnePart(ByVal name As String, ByVal steps As Long, ByVal tag As String, ByVal paint1 As String)
    Dim w As Variant
    Dim text As String
    Dim began As Double
    Dim path As String
    Dim saved As Boolean
    Dim how As String
    Dim says As String
    Dim here As Long
    PartCount = PartCount + 1
    path = Folder & "SolidWorks\" & name & ".SLDPRT"
    If DoneBefore(name, tag, name & ".SLDPRT") Then
        w = Split(Progress.Item(name), vbTab)
        If w(0) <> "none" Then
            CountUp Leaves, name & ".SLDPRT", 1
        End If
        If w(0) = "good" Then
            PartsGood = PartsGood + 1
            CountUp RightOnes, name & ".SLDPRT", 1
        Else
            Problem w(5)
        End If
        Exit Sub
    End If
    If CountOf(Started, name & tag) > 2 Then
        says = name & ": left out, because SolidWorks stopped three times while it was being made."
        SetDone "none", name, tag, 0, says
        PartsNew = PartsNew + 1
        Problem says
        Exit Sub
    End If
    If NeedsRest(200) Then
        PartCount = PartCount - 1
        Exit Sub
    End If
    ShowBusy "part " & PartCount & " of " & PartTotal & ", " & name, steps
    SetDone "start", name, tag, 0, ""
    AddLine Folder & "report.txt", name & " ..."
    ' Each step is written down before it is made, so that the report shows where SolidWorks was if it closes.
    StepLog = Folder & "report.txt"
    began = Timer
    Forget 0
    Carry = True
    Start steps
    Newest1 = NumberOf(Part)
    If Halted Then
        StopAll = True
        Problem name & ": SolidWorks did not open a new part. Choose a default part template in Tools > Options > Default Templates, then run this again."
        Exit Sub
    End If
    Faster True
    Open Folder & "steps\" & name & ".txt" For Input As #2
    Do While Not EOF(2)
        Line Input #2, text
        If Not Halted Or Left(text, 5) = "Done" & vbTab Then
            TryLine text
            If Left(text, 5) = "Done" & vbTab Then
                here = here + 1
                StepBusy here
            End If
        End If
    Loop
    Close #2
    StepLog = ""
    Halted = False
    TryEnd paint1
    saved = SaveDoc(Part, path)
    how = "good"
    says = name & ": " & StepsDone & " of " & steps & " steps"
    If Not saved Then
        how = "none"
        says = name & ": SolidWorks did not save this part. Is it open from a run before?"
    ElseIf StepsDone = 0 Then
        how = "none"
        says = name & ": none of its steps worked."
    ElseIf StepsDone < steps Or NoteCount > 0 Then
        how = "odd"
        says = says & " were made." & FirstNote(0)
    End If
    PartsNew = PartsNew + 1
    If how = "good" Then
        PartsGood = PartsGood + 1
        CountUp RightOnes, name & ".SLDPRT", 1
    Else
        Problem says
    End If
    AddLine Folder & "report.txt", "  new file " & Newest1 & ", Windows handles " & Handles(0) & " and " & Handles(1)
    AddLine Folder & "report.txt", "  " & StepsDone & " steps, " & Since(began) & " s, " & WideCount & " within the wider limit, " & WarnCount & " with a warning in SolidWorks"
    ' The numbers of every step, where something is off or was refused, or the run is a small one.
    If how <> "good" Or WarnCount > 0 Or Telling Or PartTotal <= 20 Then
        AddLine Folder & "report.txt", Trace
    End If
    If how <> "none" Then
        CountUp Leaves, name & ".SLDPRT", 1
    End If
    SetDone how, name, tag, StepsDone, says
    ClosePart 0
End Sub
' Lets go of everything in the part before it is closed. SolidWorks cannot clear away what a macro still holds.
Sub ClosePart(ByVal n As Long)
    Dim name As String
    On Error Resume Next
    name = Part.GetTitle
    Forget 0
    Set Part = Nothing
    App.CloseDoc name
End Sub
Function Handles(ByVal kind As Long) As Long
    Handles = 0
    On Error Resume Next
    Handles = GetGuiResources(GetCurrentProcess(), kind)
End Function
' The number in the name of a new file, like 150 of Part150. SolidWorks counts on until it is closed itself.
Function NumberOf(ByVal doc As Object) As Long
    Dim name As String
    Dim k As Long
    NumberOf = 0
    On Error Resume Next
    name = doc.GetTitle
    k = Len(name)
    Do While k > 0 And InStr("0123456789", Right(Left(name, k), 1)) > 0
        k = k - 1
    Loop
    NumberOf = CLng(Right(name, Len(name) - k))
End Function
' SolidWorks does not clear away all of a file that it closes, and after a hundred files or more it may close by itself. This
' stops before that, and a fresh SolidWorks goes on from here. It never stops before it has made a good number of parts, so
' that running it again always gets further.
Function NeedsRest(ByVal most As Long) As Boolean
    NeedsRest = False
    If PartsNew >= 40 And (Newest1 >= most Or PartsNew >= most) Then
        NeedsRest = True
    End If
    If PartsNew + PutNew >= 5 And (Handles(0) > 8000 Or Handles(1) > 8000) Then
        NeedsRest = True
    End If
    If NeedsRest Then
        Resting = True
        StopAll = True
    End If
End Function

' The first thing that went wrong with a part, on one line.
Function FirstNote(ByVal n As Long) As String
    Dim w As Variant
    FirstNote = ""
    w = Split(Notes, vbCrLf & "- ")
    If UBound(w) > 0 Then
        FirstNote = " " & w(1)
    End If
    If UBound(w) > 1 Then
        FirstNote = FirstNote & " And " & (UBound(w) - 1) & " more."
    End If
End Function

Sub TryLine(ByVal text As String)
    On Error GoTo Bad
    Obey text
    Exit Sub
Bad:
    Halt Err.Description & " (while " & Doing & ")"
End Sub

' The list of features is left alone while a part is made, which is a good deal faster. The part itself is drawn as it
' grows, because a screen that stands still looks like a run that hangs.
' While the steps of a part are made, SolidWorks draws neither the part, its sketches nor its tree, and is told that a command is
' running. It is quicker, and others saw SolidWorks close by itself while a program sketched until all four were set.
Sub Faster(ByVal yes As Boolean)
    On Error Resume Next
    App.CommandInProgress = yes
    Part.FeatureManager.EnableFeatureTree = Not yes
    Part.SketchManager.DisplayWhenAdded = Not yes
    Part.ActiveView.EnableGraphicsUpdate = Not yes
End Sub

Sub TryEnd(ByVal paint1 As String)
    Dim n As Long
    On Error GoTo Bad
    Restore 0
    Faster False
    ListWarnings 0
    HideHelpers 0
    Paint Part, paint1
    Settle 0
    n = CountBodies(0)
    If n <> 1 Then
        Note "It has " & n & " bodies and not one."
    End If
    Exit Sub
Bad:
    Tell "at the end: " & Err.Description
End Sub

Function CountBodies(ByVal n As Long) As Long
    Dim bodies As Variant
    CountBodies = 0
    bodies = Part.GetBodies2(0, False)
    If IsArray(bodies) Then
        CountBodies = UBound(bodies) + 1
    End If
End Function

' Red, green and blue from 0 to 1, with a space between them.
Sub Paint(ByVal doc As Object, ByVal colour As String)
    Dim w As Variant
    Dim v(8) As Double
    Dim given As Variant
    On Error Resume Next
    w = Split(colour, " ")
    v(0) = Val(w(0))
    v(1) = Val(w(1))
    v(2) = Val(w(2))
    v(3) = 1
    v(4) = 1
    v(5) = 0.5
    v(6) = 0.4
    v(7) = 0
    v(8) = 0
    given = v
    doc.MaterialPropertyValues = given
End Sub

' After the first few parts, which have one of every kind of step between them: what goes wrong in those would go wrong
' all through an engine, and that is better known after a minute than after an hour.
Sub AskToGoOn(ByVal n As Long)
    Dim text As String
    If PartsNew = 0 Or PartsGood = PartCount Then
        Exit Sub
    End If
    text = Title & ": " & (PartCount - PartsGood) & " of the first " & PartCount & " parts did not come out like in Mirum. They have every kind of step between them, so more of the same may follow." & vbCrLf & Problems & vbCrLf & vbCrLf
    AddLine Folder & "report.txt", text
    If MsgBox(Left(text, 700) & "Stop here, to send report.txt back first? Yes stops, and No goes on.", 4) = 6 Then
        StopAll = True
    End If
End Sub

' The first open file that has the name of something this macro makes, or nothing.
Function StillOpen(ByVal n As Long) As String
    Dim doc As Object
    Dim name As String
    Dim stem As String
    Dim found As String
    found = ""
    On Error Resume Next
    Set doc = App.GetFirstDocument
    Do While Not doc Is Nothing And found = "" And n < 5000
        n = n + 1
        name = doc.GetPathName
        name = Right(name, Len(name) - InStrRev(name, "\"))
        If InStrRev(name, ".") > 1 Then
            stem = Left(name, InStrRev(name, ".") - 1)
            If LCase(stem) = LCase(Title) Or Dir(Folder & "steps\" & stem & ".txt") <> "" Then
                found = name
            End If
        End If
        Set doc = doc.GetNext
    Loop
    On Error GoTo 0
    StillOpen = found
End Function

Function SaveDoc(ByVal doc As Object, ByVal path As String) As Boolean
    Dim errors As Long
    Dim warnings As Long
    Dim ok As Boolean
    ok = False
    On Error Resume Next
    ok = doc.Extension.SaveAs(path, 0, 1, Nothing, errors, warnings)
    If Not ok Then
        errors = 1
        errors = doc.SaveAs3(path, 0, 1)
        ok = (errors = 0)
    End If
    On Error GoTo 0
    SaveDoc = ok And Dir(path) <> ""
End Function

Sub CloseDoc(ByVal doc As Object)
    On Error Resume Next
    App.CloseDoc doc.GetTitle
End Sub

' ---------------------------------------------------------------- putting pieces together

Sub AddPiece(ByVal w As Variant)
    Dim a(11) As Double
    Dim k As Long
    PutCount = PutCount + 1
    ReDim Preserve PutFile(PutCount)
    ReDim Preserve PutAt(PutCount)
    PutFile(PutCount) = w(1)
    For k = 0 To 11
        a(k) = Val(w(2 + k))
        If k > 8 Then
            a(k) = a(k) / 1000
        End If
    Next k
    PutAt(PutCount) = a
End Sub

Sub OneAssembly(ByVal n As Long)
    On Error GoTo Bad
    BuildAssembly 0
    Exit Sub
Bad:
    HideNew False
    Problem AsmName & ": " & Err.Description & " (while " & Doing & ")"
    CountUp Lost, AsmName, 1
End Sub

Sub BuildAssembly(ByVal n As Long)
    Dim docs() As Object
    Dim docCount As Long
    Dim seen As Object
    Dim use1() As Long
    Dim count As Long
    Dim here As Long
    Dim path As String
    Dim file As String
    Dim w As Variant
    Dim errors As Long
    Dim warnings As Long
    Dim kind As Long
    Dim k As Long
    Dim right1 As Long
    Dim good As Boolean
    Dim says As String
    Dim began As Double
    file = AsmName & ".SLDASM"
    path = Folder & "SolidWorks\" & file
    RightPlaced = 0
    here = 0
    For k = 1 To PutCount
        RightPlaced = RightPlaced + CountOf(RightOnes, PutFile(k))
        here = here + CountOf(Leaves, PutFile(k))
    Next k
    CountUp RightOnes, file, RightPlaced
    ' A part that was made since, in this run or in one before it, is not in there yet.
    good = DoneBefore(AsmName, AsmTag, file) And PartsNew = 0 And CountOf(RowsThen, AsmName) = PartRows
    If good Then
        ' When a run stopped between the assemblies, one in this one may have got more pieces since.
        w = Split(Progress.Item(AsmName), vbTab)
        good = CLng(w(4)) = here
    End If
    If good Then
        CountUp Leaves, file, CLng(w(4))
        Placed = CLng(w(4))
        If w(0) <> "good" Then
            Problem w(5)
        End If
        Exit Sub
    End If
    If NeedsRest(200) Then
        Exit Sub
    End If
    ShowBusy "putting together " & AsmName, 1
    began = Timer
    AddLine Folder & "report.txt", AsmName & " ..."
    ' What could not be made cannot be put in.
    count = 0
    here = 0
    good = True
    ReDim use1(PutCount)
    For k = 1 To PutCount
        If CountOf(Leaves, PutFile(k)) > 0 Then
            count = count + 1
            use1(count) = k
        Else
            CountUp Lost, PutFile(k), 1
            good = False
        End If
    Next k
    Placed = 0
    If count = 0 Then
        Problem AsmName & ": none of its pieces could be made."
        Exit Sub
    End If
    Doing = "opening the pieces"
    Set seen = CreateObject("Scripting.Dictionary")
    docCount = 0
    HideNew True
    For k = 1 To count
        If Not seen.Exists(PutFile(use1(k))) Then
            seen.Add PutFile(use1(k)), k
            kind = 1
            If LCase(Right(PutFile(use1(k)), 7)) = ".sldasm" Then
                kind = 2
            End If
            docCount = docCount + 1
            ReDim Preserve docs(docCount)
            Set docs(docCount) = App.OpenDoc6(Folder & "SolidWorks\" & PutFile(use1(k)), kind, 1, "", errors, warnings)
        End If
    Next k
    HideNew False
    Doing = "opening a new assembly"
    Set Asm = Nothing
    file = Template(9, ".asmdot")
    If file <> "" Then
        Set Asm = App.NewDocument(file, 0, 0, 0)
    End If
    If Asm Is Nothing Then
        Set Asm = App.NewAssembly
    End If
    If Asm Is Nothing Then
        Problem AsmName & ": SolidWorks did not open a new assembly. Choose a default assembly template in Tools > Options > Default Templates, then run this again."
        StopAll = True
        Exit Sub
    End If
    InRight = 0
    right1 = PutAll(use1, count)
    here = InRight
    Doing = "saving the assembly"
    If right1 < count Then
        good = False
        says = AsmName & ": " & (count - right1) & " of " & count & " pieces are not where they belong."
        Problem says
    End If
    On Error Resume Next
    Asm.ShowNamedView2 "", 7
    Asm.ViewZoomtofit2
    On Error GoTo 0
    file = AsmName & ".SLDASM"
    If Not SaveDoc(Asm, path) Then
        Problem AsmName & ": SolidWorks did not save this assembly. Is it open from a run before?"
        here = 0
    End If
    For k = 1 To docCount
        If Not docs(k) Is Nothing Then
            CloseDoc docs(k)
            Set docs(k) = Nothing
        End If
    Next k
    Placed = here
    AddLine Folder & "report.txt", "  " & here & " pieces, " & Since(began) & " s"
    If here > 0 Then
        CountUp Leaves, file, here
    End If
    If good And here > 0 Then
        SetDone "good", AsmName, AsmTag, here, ""
    Else
        SetDone "odd", AsmName, AsmTag & "-", here, says
    End If
    ' The last one is the whole engine, and it stays open.
    If AsmName <> Title Then
        CloseDoc Asm
        Set Asm = Nothing
    End If
    PutNew = PutNew + 1
    AddLine Folder & "report.txt", "  Windows handles " & Handles(0) & " and " & Handles(1)
End Sub

Sub HideNew(ByVal yes As Boolean)
    On Error Resume Next
    App.DocumentVisible Not yes, 1
    App.DocumentVisible Not yes, 2
End Sub

' Puts the pieces in and gives how many are where they belong.
Function PutAll(ByRef use1() As Long, ByVal count As Long) As Long
    Dim names() As String
    Dim places() As Double
    Dim systems() As String
    Dim a As Variant
    Dim b As Variant
    Dim c As Variant
    Dim made1 As Variant
    Dim one As Object
    Dim j As Long
    Dim k As Long
    Dim n As Long
    Dim ok As Boolean
    ReDim names(count - 1)
    ReDim systems(count - 1)
    ReDim places(16 * count - 1)
    For k = 1 To count
        names(k - 1) = Folder & "SolidWorks\" & PutFile(use1(k))
        For j = 0 To 11
            places(16 * (k - 1) + j) = PutAt(use1(k))(j)
        Next j
        places(16 * (k - 1) + 12) = 1
    Next k
    Doing = "putting the pieces in"
    a = names
    b = places
    c = systems
    On Error Resume Next
    made1 = Asm.AddComponents3((a), (b), (c))
    On Error GoTo 0
    n = 0
    For k = 1 To count
        Set one = Nothing
        If IsArray(made1) Then
            If UBound(made1) >= k - 1 Then
                Set one = made1(k - 1)
            End If
        End If
        If one Is Nothing Then
            On Error Resume Next
            Set one = Asm.AddComponent5(names(k - 1), 0, "", False, "", 0, 0, 0)
            On Error GoTo 0
        End If
        If Not one Is Nothing Then
            ok = IsAt(one, PutAt(use1(k)))
            If Not ok Then
                PutRight one, PutAt(use1(k))
                ok = IsAt(one, PutAt(use1(k)))
            End If
            If ok Then
                n = n + 1
                InRight = InRight + CountOf(Leaves, PutFile(use1(k)))
            Else
                Tell PutFile(use1(k)) & " is not where it belongs"
            End If
            ' Nothing holds it there yet, so it is fixed, or a pull with the mouse would move it.
            On Error Resume Next
            ok = one.Select4(k > 1, Nothing, False)
            On Error GoTo 0
        End If
    Next k
    On Error Resume Next
    Asm.FixComponent
    Asm.ClearSelection2 True
    On Error GoTo 0
    PutAll = n
End Function

Function IsAt(ByVal one As Object, ByVal at As Variant) As Boolean
    Dim a As Variant
    Dim k As Long
    Dim off As Double
    IsAt = False
    On Error Resume Next
    a = one.Transform2.ArrayData
    If IsArray(a) Then
        IsAt = True
        For k = 0 To 11
            off = Abs(a(k) - at(k))
            If off > 0.000001 Then
                IsAt = False
            End If
        Next k
    End If
End Function

Sub PutRight(ByVal one As Object, ByVal at As Variant)
    Dim a(15) As Double
    Dim given As Variant
    Dim t As Object
    Dim ok As Boolean
    Dim k As Long
    On Error Resume Next
    For k = 0 To 11
        a(k) = at(k)
    Next k
    a(12) = 1
    given = a
    Set t = App.GetMathUtility.CreateTransform((given))
    If Not t Is Nothing Then
        Set one.Transform2 = t
        If Not IsAt(one, at) Then
            ok = one.SetTransformAndSolve2(t)
        End If
    End If
End Sub

' ---------------------------------------------------------------- what came of it

Sub Summary(ByVal n As Long)
    Dim text As String
    If Resting Then
        text = Title & ": " & PartCount & " of " & PartTotal & " parts are done. SolidWorks needs a fresh start now, because it can close by itself after many parts in a row." & vbCrLf & vbCrLf & "Please close SolidWorks, open it again and run this again. It goes on from here."
        AddLine Folder & "report.txt", text
        HideBusy 0
        MsgBox text
        Exit Sub
    End If
    text = Title & ": " & PartsGood & " of " & PartTotal & " parts came out like in Mirum, and " & Placed & " of " & Wanted & " pieces are in place."
    If RightPlaced < Placed Then
        text = text & " " & (Placed - RightPlaced) & " of those pieces are of a part that did not come out right."
    End If
    If ProblemCount = 0 And PartsGood = PartTotal And Placed = Wanted Then
        text = text & vbCrLf & vbCrLf & "Every step of every part has the volume and the place that it has in Mirum. It is all in the folder SolidWorks, beside this macro."
    Else
        text = text & vbCrLf & Problems
        If ProblemCount > 12 Then
            text = text & vbCrLf & "- and " & (ProblemCount - 12) & " more, in report.txt."
        End If
        text = text & vbCrLf & vbCrLf & "Please send report.txt back. Running the macro again goes on where it stopped."
    End If
    AddLine Folder & "report.txt", text
    HideBusy 0
    If Len(text) > 1000 Then
        text = Left(text, 990) & " ..."
    End If
    MsgBox text
End Sub

Sub EngineBroke(ByVal why As String)
    Dim text As String
    text = Title & " stopped: " & why & " (while " & Doing & ")"
    If Folder <> "" Then
        AddLine Folder & "report.txt", text
    End If
    Restore 0
    Faster False
    HideNew False
    HideBusy 0
    MsgBox text & vbCrLf & vbCrLf & "Please send report.txt back. Running the macro again goes on where it stopped."
End Sub
